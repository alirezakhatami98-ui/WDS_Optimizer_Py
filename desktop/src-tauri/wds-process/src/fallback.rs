use std::{
    io,
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex},
    thread,
    time::{Duration, Instant},
};

use super::{LaunchSpec, Launched};

pub struct ContainedProcess {
    child: Mutex<Child>,
}

impl ContainedProcess {
    /// Returns `true` once the direct child has exited. `None` waits forever.
    pub fn wait(&self, timeout: Option<Duration>) -> io::Result<bool> {
        let deadline = timeout.map(|limit| Instant::now() + limit);
        loop {
            if self.lock()?.try_wait()?.is_some() {
                return Ok(true);
            }
            if deadline.is_some_and(|end| Instant::now() >= end) {
                return Ok(false);
            }
            thread::sleep(Duration::from_millis(25));
        }
    }

    pub fn kill_tree(&self) -> io::Result<()> {
        let mut child = self.lock()?;
        if child.try_wait()?.is_none() {
            child.kill()?;
        }
        Ok(())
    }

    fn lock(&self) -> io::Result<std::sync::MutexGuard<'_, Child>> {
        self.child
            .lock()
            .map_err(|_| io::Error::other("process state is unavailable"))
    }
}

pub fn launch(spec: &LaunchSpec) -> io::Result<Launched> {
    let mut child = Command::new(&spec.program)
        .args(&spec.args)
        .current_dir(&spec.current_dir)
        .envs(spec.envs.iter().map(|(key, value)| (key, value)))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    let missing = || io::Error::other("child pipe was not available");
    let stdin = child.stdin.take().ok_or_else(missing)?;
    let stdout = child.stdout.take().ok_or_else(missing)?;
    let stderr = child.stderr.take().ok_or_else(missing)?;
    Ok(Launched {
        process: Arc::new(ContainedProcess {
            child: Mutex::new(child),
        }),
        stdin: Box::new(stdin),
        stdout: Box::new(stdout),
        stderr: Box::new(stderr),
    })
}
