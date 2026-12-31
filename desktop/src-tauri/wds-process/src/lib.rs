//! Child process containment.
//!
//! On Windows the adapter is created already inside a Job Object, so it and
//! everything it starts die when the job is terminated or when this process
//! exits or crashes and Windows closes the job handle. Other platforms are
//! for development only and terminate just the direct child.

use std::{
    ffi::OsString,
    io::{self, Read, Write},
    path::PathBuf,
    sync::Arc,
};

#[cfg(windows)]
mod windows;
#[cfg(windows)]
pub use self::windows::{launch, ContainedProcess};

#[cfg(not(windows))]
mod fallback;
#[cfg(not(windows))]
pub use self::fallback::{launch, ContainedProcess};

#[cfg(any(windows, test))]
mod cmdline;

pub mod lifecycle;

#[cfg(test)]
mod tests;

/// What to run. `envs` are added to the inherited environment.
pub struct LaunchSpec {
    pub program: OsString,
    pub args: Vec<OsString>,
    pub current_dir: PathBuf,
    pub envs: Vec<(OsString, OsString)>,
}

pub struct Launched {
    pub process: Arc<ContainedProcess>,
    pub stdin: Box<dyn Write + Send>,
    pub stdout: Box<dyn Read + Send>,
    pub stderr: Box<dyn Read + Send>,
}

impl lifecycle::Stoppable for ContainedProcess {
    fn wait_exit(&self, timeout: std::time::Duration) -> io::Result<bool> {
        self.wait(Some(timeout))
    }

    fn kill_tree(&self) -> io::Result<()> {
        ContainedProcess::kill_tree(self)
    }
}
