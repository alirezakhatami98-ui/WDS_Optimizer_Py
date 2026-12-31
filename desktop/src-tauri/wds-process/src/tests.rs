//! Real process tests. The test binary re-runs itself as the child, so no
//! external tools are needed.

use std::{
    ffi::OsString,
    io::{BufRead, BufReader, Write},
    process::Command,
    time::{Duration, Instant},
};

use super::{launch, LaunchSpec, Launched};
use crate::lifecycle::{stop_bounded, StopOutcome};

const ROLE: &str = "WDS_TEST_ROLE";

fn helper_spec(role: &str) -> LaunchSpec {
    LaunchSpec {
        program: std::env::current_exe().unwrap().into_os_string(),
        args: [
            "--exact",
            "tests::helper",
            "--nocapture",
            "--test-threads=1",
        ]
        .map(OsString::from)
        .to_vec(),
        current_dir: std::env::temp_dir(),
        envs: vec![(ROLE.into(), role.into())],
    }
}

/// Does nothing in a normal test run. The sleeping child is left running on
/// purpose: terminating it is what the job tests check.
#[allow(clippy::zombie_processes)]
#[test]
fn helper() {
    let Ok(role) = std::env::var(ROLE) else {
        return;
    };
    match role.as_str() {
        "echo" => {
            let mut line = String::new();
            std::io::stdin().read_line(&mut line).unwrap();
            println!("\necho:{}", line.trim_end());
        }
        "sleep" => std::thread::sleep(Duration::from_secs(60)),
        "parent" | "parent-exits" => {
            let child = Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "tests::helper", "--nocapture"])
                .env(ROLE, "sleep")
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .spawn()
                .unwrap();
            println!("\npid:{}", child.id());
            if role == "parent" {
                std::thread::sleep(Duration::from_secs(60));
            }
        }
        other => panic!("unknown role {other}"),
    }
}

fn read_tagged(launched: &mut Option<Box<dyn std::io::Read + Send>>, tag: &str) -> String {
    let mut reader = BufReader::new(launched.take().unwrap());
    let mut line = String::new();
    loop {
        line.clear();
        assert_ne!(reader.read_line(&mut line).unwrap(), 0, "no {tag} line");
        // The test harness may print on the same line.
        if let Some(start) = line.find(tag) {
            return line[start + tag.len()..].trim().to_string();
        }
    }
}

#[test]
fn pipes_carry_data_in_both_directions() {
    let Launched {
        process,
        mut stdin,
        stdout,
        ..
    } = launch(&helper_spec("echo")).unwrap();
    stdin.write_all(b"hello world\n").unwrap();
    stdin.flush().unwrap();
    assert_eq!(read_tagged(&mut Some(stdout), "echo:"), "hello world");
    assert!(process.wait(Some(Duration::from_secs(20))).unwrap());
}

#[test]
fn an_unresponsive_child_is_forced_to_stop() {
    let launched = launch(&helper_spec("sleep")).unwrap();
    let started = Instant::now();
    let outcome = stop_bounded(&*launched.process, || {}, Duration::from_millis(200)).unwrap();
    assert_eq!(outcome, StopOutcome::Forced);
    assert!(started.elapsed() < Duration::from_secs(20));
}

#[test]
fn a_missing_program_is_reported() {
    let mut spec = helper_spec("sleep");
    spec.program = "wds-no-such-program".into();
    assert!(launch(&spec).is_err());
}

#[cfg(windows)]
mod job {
    use super::*;
    use std::os::windows::io::{FromRawHandle, OwnedHandle};
    use windows_sys::Win32::System::Threading::{OpenProcess, WaitForSingleObject};

    /// A handle to the grandchild, opened while it is certainly alive.
    fn watch(pid: &str) -> OwnedHandle {
        const SYNCHRONIZE: u32 = 0x0010_0000;
        let handle = unsafe { OpenProcess(SYNCHRONIZE, 0, pid.parse().unwrap()) };
        assert!(!handle.is_null(), "grandchild is not running");
        unsafe { OwnedHandle::from_raw_handle(handle as _) }
    }

    fn exited(handle: &OwnedHandle, millis: u32) -> bool {
        use std::os::windows::io::AsRawHandle;
        unsafe { WaitForSingleObject(handle.as_raw_handle() as _, millis) == 0 }
    }

    #[test]
    fn terminating_the_job_kills_grandchildren() {
        let launched = launch(&helper_spec("parent")).unwrap();
        let grandchild = watch(&read_tagged(&mut Some(launched.stdout), "pid:"));
        assert!(!exited(&grandchild, 0));
        launched.process.kill_tree().unwrap();
        assert!(exited(&grandchild, 10_000));
    }

    /// What happens when the desktop process crashes: Windows closes its
    /// handles and no code of ours runs.
    #[test]
    fn closing_the_job_handle_kills_the_tree() {
        let launched = launch(&helper_spec("parent")).unwrap();
        let grandchild = watch(&read_tagged(&mut Some(launched.stdout), "pid:"));
        drop(launched.process);
        assert!(exited(&grandchild, 10_000));
    }

    #[test]
    fn descendants_of_an_exited_root_are_reaped() {
        let launched = launch(&helper_spec("parent-exits")).unwrap();
        let grandchild = watch(&read_tagged(&mut Some(launched.stdout), "pid:"));
        assert!(launched
            .process
            .wait(Some(Duration::from_secs(20)))
            .unwrap());
        assert!(!exited(&grandchild, 0));
        let outcome = stop_bounded(&*launched.process, || {}, Duration::from_secs(1)).unwrap();
        assert_eq!(outcome, StopOutcome::Graceful);
        assert!(exited(&grandchild, 10_000));
    }
}

/// Drives the real Python adapter through the launcher. Set
/// `WDS_TEST_PYTHON` to an interpreter that has `wds_optimizer` installed.
#[test]
fn python_adapter_starts_and_stops_gracefully() {
    let Some(python) = std::env::var_os("WDS_TEST_PYTHON") else {
        eprintln!("skipped: WDS_TEST_PYTHON is not set");
        return;
    };
    let data = std::env::temp_dir().join(format!("wds-adapter-test-{}", std::process::id()));
    let Launched {
        process,
        mut stdin,
        stdout,
        ..
    } = launch(&LaunchSpec {
        program: python,
        args: ["-u", "-m", "wds_optimizer.desktop_adapter"]
            .map(OsString::from)
            .to_vec(),
        current_dir: std::env::temp_dir(),
        envs: vec![
            ("WDS_DESKTOP_DATA_DIR".into(), data.join("app").into()),
            ("WDS_OPTIMIZER_DATA_DIR".into(), data.join("plugins").into()),
        ],
    })
    .unwrap();

    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    reader.read_line(&mut line).unwrap();
    assert!(line.contains(r#""type":"ready""#), "unexpected: {line}");

    let outcome = stop_bounded(
        &*process,
        || {
            stdin
                .write_all(b"{\"protocol_version\":1,\"request_id\":\"t\",\"type\":\"shutdown\",\"payload\":{}}\n")
                .unwrap();
        },
        Duration::from_secs(30),
    )
    .unwrap();
    assert_eq!(outcome, StopOutcome::Graceful);
    let _ = std::fs::remove_dir_all(data);
}
