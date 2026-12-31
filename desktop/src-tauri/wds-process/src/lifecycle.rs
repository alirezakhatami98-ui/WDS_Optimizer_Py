//! Platform-neutral shutdown order: ask, wait a bounded time, then force.

use std::{io, time::Duration};

pub trait Stoppable {
    /// `Ok(true)` once the root process has exited.
    fn wait_exit(&self, timeout: Duration) -> io::Result<bool>;
    /// Terminate the root process and its descendants.
    fn kill_tree(&self) -> io::Result<()>;
}

#[derive(Debug, PartialEq, Eq)]
pub enum StopOutcome {
    Graceful,
    Forced,
}

const REAP_TIMEOUT: Duration = Duration::from_secs(5);

/// `request_shutdown` must not block. The tree is terminated in every case,
/// so descendants cannot outlive a root that exited cleanly.
pub fn stop_bounded(
    process: &impl Stoppable,
    request_shutdown: impl FnOnce(),
    grace: Duration,
) -> io::Result<StopOutcome> {
    request_shutdown();
    let graceful = process.wait_exit(grace);
    let killed = process.kill_tree();
    if graceful? {
        return killed.map(|()| StopOutcome::Graceful);
    }
    killed?;
    if process.wait_exit(REAP_TIMEOUT)? {
        Ok(StopOutcome::Forced)
    } else {
        Err(io::Error::other("process did not exit after termination"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    #[derive(Default)]
    struct Fake {
        exits_when_asked: bool,
        survives_kill: bool,
        log: RefCell<Vec<&'static str>>,
    }

    impl Stoppable for Fake {
        fn wait_exit(&self, _: Duration) -> io::Result<bool> {
            let killed = self.log.borrow().contains(&"kill");
            self.log.borrow_mut().push("wait");
            Ok(self.exits_when_asked || (killed && !self.survives_kill))
        }

        fn kill_tree(&self) -> io::Result<()> {
            self.log.borrow_mut().push("kill");
            Ok(())
        }
    }

    fn run(fake: &Fake) -> io::Result<StopOutcome> {
        stop_bounded(
            fake,
            || fake.log.borrow_mut().push("ask"),
            Duration::from_millis(1),
        )
    }

    #[test]
    fn graceful_exit_still_reaps_descendants() {
        let fake = Fake {
            exits_when_asked: true,
            ..Fake::default()
        };
        assert_eq!(run(&fake).unwrap(), StopOutcome::Graceful);
        assert_eq!(*fake.log.borrow(), ["ask", "wait", "kill"]);
    }

    #[test]
    fn unresponsive_process_is_forced_after_the_grace_period() {
        let fake = Fake::default();
        assert_eq!(run(&fake).unwrap(), StopOutcome::Forced);
        assert_eq!(*fake.log.borrow(), ["ask", "wait", "kill", "wait"]);
    }

    #[test]
    fn a_process_that_cannot_be_killed_is_an_error() {
        let fake = Fake {
            survives_kill: true,
            ..Fake::default()
        };
        assert!(run(&fake).is_err());
    }
}
