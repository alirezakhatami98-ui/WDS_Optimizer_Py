use std::{
    ffi::OsString,
    io::{BufRead, BufReader, Read, Write},
    path::PathBuf,
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc::{sync_channel, SyncSender, TrySendError},
        Arc, Mutex,
    },
    thread,
    time::Duration,
};

use tauri::{Emitter, Manager, State};

use wds_process::{lifecycle, ContainedProcess, LaunchSpec, Launched};

const MAX_IPC_BYTES: usize = 16 * 1024 * 1024;
/// Messages waiting for the adapter to read them.
const OUTBOX_CAPACITY: usize = 32;
const SHUTDOWN_GRACE: Duration = Duration::from_secs(10);
const SHUTDOWN_MESSAGE: &str =
    r#"{"protocol_version":1,"request_id":"desktop-shutdown","type":"shutdown","payload":{}}"#;

struct Session {
    process: Arc<ContainedProcess>,
    outbox: SyncSender<String>,
}

#[derive(Clone, Default)]
struct AdapterState {
    /// Held for the whole of a start or stop, so two adapters never overlap.
    lifecycle: Arc<Mutex<()>>,
    /// Held only briefly; sending must never wait for a start or stop.
    session: Arc<Mutex<Option<Session>>>,
    /// Identifies the newest adapter; events from older ones are dropped.
    generation: Arc<AtomicU64>,
}

fn repository_root() -> Result<PathBuf, String> {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(|desktop| desktop.parent())
        .map(PathBuf::from)
        .ok_or_else(|| "Could not resolve the WDS repository root.".to_string())
}

fn python_executable(root: &PathBuf) -> String {
    if let Ok(value) = std::env::var("WDS_DESKTOP_PYTHON") {
        if !value.trim().is_empty() {
            return value;
        }
    }

    let venv_python = root.join(".venv").join("Scripts").join("python.exe");
    if venv_python.is_file() {
        return venv_python.to_string_lossy().into_owned();
    }
    "python".to_string()
}

fn adapter_launch_spec(app: &tauri::AppHandle) -> Result<LaunchSpec, String> {
    let override_python = std::env::var("WDS_DESKTOP_PYTHON")
        .ok()
        .filter(|value| !value.trim().is_empty());
    let use_source_runtime = override_python.is_some() || cfg!(debug_assertions);
    let app_data = app
        .path()
        .app_data_dir()
        .map_err(|error| format!("Could not resolve the application data directory: {error}"))?;
    std::fs::create_dir_all(&app_data)
        .map_err(|error| format!("Could not create the application data directory: {error}"))?;

    let data_dir = (
        OsString::from("WDS_DESKTOP_DATA_DIR"),
        app_data.clone().into_os_string(),
    );
    if use_source_runtime {
        let root = repository_root()?;
        let executable = override_python.unwrap_or_else(|| python_executable(&root));
        let source = root.join("src");
        let python_path = match std::env::var_os("PYTHONPATH") {
            Some(existing) => {
                let mut paths = vec![source];
                paths.extend(std::env::split_paths(&existing));
                std::env::join_paths(paths).map_err(|e| e.to_string())?
            }
            None => source.into_os_string(),
        };
        return Ok(LaunchSpec {
            program: executable.into(),
            args: ["-u", "-m", "wds_optimizer.desktop_adapter"]
                .map(OsString::from)
                .to_vec(),
            current_dir: root,
            envs: vec![data_dir, ("PYTHONPATH".into(), python_path)],
        });
    }

    let resource_dir = app
        .path()
        .resource_dir()
        .map_err(|error| format!("Could not locate bundled application resources: {error}"))?;
    let executable = resource_dir
        .join("python-runtime")
        .join("wds-python-runtime.exe");
    if !executable.is_file() {
        return Err(format!(
            "The bundled Python runtime was not found at {}. Rebuild the desktop package.",
            executable.display()
        ));
    }
    Ok(LaunchSpec {
        program: executable.into_os_string(),
        args: vec!["--desktop-adapter".into()],
        current_dir: app_data,
        envs: vec![data_dir],
    })
}

fn read_adapter_output(stdout: impl Read, emit: impl Fn(&str, String)) {
    let mut reader = BufReader::new(stdout);
    let mut frame = Vec::new();
    let mut oversized = false;
    loop {
        let available = match reader.fill_buf() {
            Ok(bytes) => bytes,
            Err(error) => {
                eprintln!("WDS Python adapter stdout read failed: {error}");
                break;
            }
        };
        if available.is_empty() {
            break;
        }

        let newline = available.iter().position(|byte| *byte == b'\n');
        let consumed = newline.map_or(available.len(), |index| index + 1);
        if !oversized {
            if frame.len().saturating_add(consumed) <= MAX_IPC_BYTES + 1 {
                frame.extend_from_slice(&available[..consumed]);
            } else {
                oversized = true;
                frame.clear();
            }
        }
        reader.consume(consumed);

        if newline.is_some() {
            if oversized {
                emit(
                        "python-adapter-message",
                        r#"{"protocol_version":1,"request_id":null,"type":"protocol_error","payload":{"message":"Adapter output exceeded the IPC frame limit."}}"#.to_string(),
                    );
            } else {
                let value = String::from_utf8_lossy(&frame).trim_end().to_string();
                emit("python-adapter-message", value);
            }
            frame.clear();
            oversized = false;
        }
    }

    if oversized || !frame.is_empty() {
        emit(
                "python-adapter-message",
                r#"{"protocol_version":1,"request_id":null,"type":"protocol_error","payload":{"message":"Adapter output ended with an oversized or unterminated IPC frame."}}"#.to_string(),
            );
    }
}

fn spawn_adapter(app: &tauri::AppHandle, state: &AdapterState) -> Result<Session, String> {
    let spec = adapter_launch_spec(app)?;
    let Launched {
        process,
        mut stdin,
        stdout,
        stderr,
    } = wds_process::launch(&spec).map_err(|e| {
        format!("Could not start the Python adapter inside its process container. Check the development .venv or bundled desktop runtime. {e}")
    })?;

    // Writes happen on their own thread so that an adapter that stops reading
    // cannot block a command or shutdown. Killing the adapter ends a blocked
    // write with an error.
    let (outbox, queued) = sync_channel::<String>(OUTBOX_CAPACITY);
    thread::spawn(move || {
        for message in queued {
            let written = stdin
                .write_all(message.as_bytes())
                .and_then(|()| stdin.write_all(b"\n"))
                .and_then(|()| stdin.flush());
            if let Err(error) = written {
                eprintln!("WDS Python adapter stdin write failed: {error}");
                break;
            }
        }
    });

    let generation = state.generation.fetch_add(1, Ordering::SeqCst) + 1;
    let current = state.generation.clone();
    let stdout_app = app.clone();
    thread::spawn(move || {
        let emit = |event: &str, payload: String| {
            if current.load(Ordering::SeqCst) == generation {
                let _ = stdout_app.emit(event, payload);
            }
        };
        read_adapter_output(stdout, emit);
        if current.load(Ordering::SeqCst) == generation {
            let _ = stdout_app.emit("python-adapter-exited", ());
        }
    });

    thread::spawn(move || {
        let mut reader = BufReader::new(stderr);
        let mut line = String::new();
        loop {
            line.clear();
            match reader.read_line(&mut line) {
                Ok(0) => break,
                Ok(_) => eprintln!("[WDS Python adapter] {}", line.trim_end()),
                Err(error) => {
                    eprintln!("WDS Python adapter stderr read failed: {error}");
                    break;
                }
            }
        }
    });

    // If the adapter exits on its own, take any descendants down with it.
    let watched = process.clone();
    thread::spawn(move || {
        if matches!(watched.wait(None), Ok(true)) {
            let _ = watched.kill_tree();
        }
    });

    Ok(Session { process, outbox })
}

impl AdapterState {
    fn start(&self, app: &tauri::AppHandle) -> Result<(), String> {
        let _lifecycle = self
            .lifecycle
            .lock()
            .map_err(|_| "Adapter state is unavailable.")?;
        let mut slot = self
            .session
            .lock()
            .map_err(|_| "Adapter state is unavailable.")?;
        if let Some(existing) = slot.as_ref() {
            if !existing
                .process
                .wait(Some(Duration::ZERO))
                .map_err(|e| e.to_string())?
            {
                let _ = app.emit(
                    "python-adapter-message",
                    r#"{"protocol_version":1,"request_id":null,"type":"ready","payload":{"protocol_version":1,"adapter":"wds_optimizer.desktop_adapter"}}"#,
                );
                return Ok(());
            }
            *slot = None;
        }
        *slot = Some(spawn_adapter(app, self)?);
        Ok(())
    }

    fn send(&self, message: String) -> Result<(), String> {
        let slot = self
            .session
            .lock()
            .map_err(|_| "Adapter state is unavailable.")?;
        let session = slot.as_ref().ok_or("Python adapter is not running.")?;
        session
            .outbox
            .try_send(message)
            .map_err(|error| match error {
                TrySendError::Full(_) => "Python adapter is not accepting messages.".to_string(),
                TrySendError::Disconnected(_) => "Python adapter is not running.".to_string(),
            })
    }

    fn stop(&self) -> Result<(), String> {
        let _lifecycle = self
            .lifecycle
            .lock()
            .map_err(|_| "Adapter state is unavailable.")?;
        let session = self
            .session
            .lock()
            .map_err(|_| "Adapter state is unavailable.")?
            .take();
        let Some(session) = session else {
            return Ok(());
        };
        lifecycle::stop_bounded(
            &*session.process,
            || {
                let _ = session.outbox.try_send(SHUTDOWN_MESSAGE.to_string());
            },
            SHUTDOWN_GRACE,
        )
        .map(|_| ())
        .map_err(|e| e.to_string())
    }
}

#[tauri::command]
async fn start_python_adapter(
    app: tauri::AppHandle,
    state: State<'_, AdapterState>,
) -> Result<(), String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || state.start(&app))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn send_python_adapter_message(
    state: State<'_, AdapterState>,
    message: String,
) -> Result<(), String> {
    if message.len() > MAX_IPC_BYTES || message.contains('\n') || message.contains('\r') {
        return Err("IPC message is too large or contains a line break.".to_string());
    }
    state.send(message)
}

#[tauri::command]
async fn stop_python_adapter(state: State<'_, AdapterState>) -> Result<(), String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || state.stop())
        .await
        .map_err(|e| e.to_string())?
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(AdapterState::default())
        .invoke_handler(tauri::generate_handler![
            start_python_adapter,
            send_python_adapter_message,
            stop_python_adapter
        ])
        .build(tauri::generate_context!())
        .expect("error while building WDS Optimizer desktop application");

    app.run(|handle, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            if let Err(error) = handle.state::<AdapterState>().stop() {
                eprintln!("WDS Python adapter shutdown failed: {error}");
            }
        }
    });
}
