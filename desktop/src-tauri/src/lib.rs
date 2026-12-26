use std::{
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};

use tauri::{Emitter, Manager, State};

const MAX_IPC_BYTES: usize = 16 * 1024 * 1024;
const WINDOWS_CREATE_NO_WINDOW: u32 = 0x0800_0000;

struct AdapterProcess {
    child: Child,
    stdin: ChildStdin,
}

#[derive(Default)]
struct AdapterState {
    process: Mutex<Option<AdapterProcess>>,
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

fn adapter_command(app: &tauri::AppHandle) -> Result<Command, String> {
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

    let mut command;
    if use_source_runtime {
        let root = repository_root()?;
        let executable = override_python.unwrap_or_else(|| python_executable(&root));
        command = Command::new(executable);
        command
            .arg("-u")
            .arg("-m")
            .arg("wds_optimizer.desktop_adapter")
            .current_dir(&root)
            .env("WDS_DESKTOP_DATA_DIR", &app_data)
            .env("PYTHONPATH", {
                let source = root.join("src");
                match std::env::var_os("PYTHONPATH") {
                    Some(existing) => {
                        let mut paths = vec![source];
                        paths.extend(std::env::split_paths(&existing));
                        std::env::join_paths(paths).map_err(|e| e.to_string())?
                    }
                    None => source.into_os_string(),
                }
            });
    } else {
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
        command = Command::new(executable);
        command
            .arg("--desktop-adapter")
            .current_dir(&app_data)
            .env("WDS_DESKTOP_DATA_DIR", &app_data);
    }

    command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(WINDOWS_CREATE_NO_WINDOW);
    }

    Ok(command)
}

#[tauri::command]
fn start_python_adapter(
    app: tauri::AppHandle,
    state: State<'_, AdapterState>,
) -> Result<(), String> {
    let mut slot = state.process.lock().map_err(|_| "Adapter state is unavailable.")?;
    if let Some(existing) = slot.as_mut() {
        if existing.child.try_wait().map_err(|e| e.to_string())?.is_none() {
            let _ = app.emit(
                "python-adapter-message",
                r#"{"protocol_version":1,"request_id":null,"type":"ready","payload":{"protocol_version":1,"adapter":"wds_optimizer.desktop_adapter"}}"#,
            );
            return Ok(());
        }
        *slot = None;
    }

    let mut child = adapter_command(&app)?.spawn().map_err(|e| {
        format!("Could not start the Python adapter. Check the development .venv or bundled desktop runtime. {e}")
    })?;
    let stdin = child.stdin.take().ok_or("Python adapter stdin was not available.")?;
    let stdout = child.stdout.take().ok_or("Python adapter stdout was not available.")?;
    let stderr = child.stderr.take().ok_or("Python adapter stderr was not available.")?;

    let stdout_app = app.clone();
    thread::spawn(move || {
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
                    let _ = stdout_app.emit(
                        "python-adapter-message",
                        r#"{"protocol_version":1,"request_id":null,"type":"protocol_error","payload":{"message":"Adapter output exceeded the IPC frame limit."}}"#,
                    );
                } else {
                    let value = String::from_utf8_lossy(&frame).trim_end().to_string();
                    let _ = stdout_app.emit("python-adapter-message", value);
                }
                frame.clear();
                oversized = false;
            }
        }

        if oversized || !frame.is_empty() {
            let _ = stdout_app.emit(
                "python-adapter-message",
                r#"{"protocol_version":1,"request_id":null,"type":"protocol_error","payload":{"message":"Adapter output ended with an oversized or unterminated IPC frame."}}"#,
            );
        }
        let _ = stdout_app.emit("python-adapter-exited", ());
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

    *slot = Some(AdapterProcess { child, stdin });
    Ok(())
}

#[tauri::command]
fn send_python_adapter_message(
    state: State<'_, AdapterState>,
    message: String,
) -> Result<(), String> {
    if message.len() > MAX_IPC_BYTES || message.contains('\n') || message.contains('\r') {
        return Err("IPC message is too large or contains a line break.".to_string());
    }
    let mut slot = state.process.lock().map_err(|_| "Adapter state is unavailable.")?;
    let process = slot.as_mut().ok_or("Python adapter is not running.")?;
    process.stdin.write_all(message.as_bytes()).map_err(|e| e.to_string())?;
    process.stdin.write_all(b"\n").map_err(|e| e.to_string())?;
    process.stdin.flush().map_err(|e| e.to_string())
}

fn stop_process(slot: &mut Option<AdapterProcess>) -> Result<(), String> {
    let Some(mut process) = slot.take() else {
        return Ok(());
    };

    let shutdown = r#"{"protocol_version":1,"request_id":"desktop-shutdown","type":"shutdown","payload":{}}"#;
    let _ = process.stdin.write_all(shutdown.as_bytes());
    let _ = process.stdin.write_all(b"\n");
    let _ = process.stdin.flush();

    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        match process.child.try_wait() {
            Ok(Some(_)) => return Ok(()),
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(50)),
            Ok(None) => {
                process.child.kill().map_err(|e| e.to_string())?;
                let _ = process.child.wait();
                return Ok(());
            }
            Err(error) => return Err(error.to_string()),
        }
    }
}

#[tauri::command]
fn stop_python_adapter(state: State<'_, AdapterState>) -> Result<(), String> {
    let mut slot = state.process.lock().map_err(|_| "Adapter state is unavailable.")?;
    stop_process(&mut slot)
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
            let state = handle.state::<AdapterState>();
            if let Ok(mut slot) = state.process.lock() {
                let _ = stop_process(&mut slot);
            };
        }
    });
}
