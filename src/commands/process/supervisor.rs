//! Only called in a dedicated xumi process: PR_SET_CHILD_SUBREAPER, signal
//! handlers and waitpid(-1) must never affect another tool or caller.
use super::{Observation, Resources};
use std::collections::BTreeSet;
use std::fs;
use std::io;
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicI32, Ordering};
use std::time::{Duration, Instant};

static CANCEL: AtomicI32 = AtomicI32::new(0);
extern "C" fn cancel(signal: i32) {
    CANCEL.store(signal, Ordering::Relaxed);
}

fn setup(parent: Option<u32>) -> io::Result<()> {
    fs::metadata("/proc/thread-self/children")?;
    // SAFETY: cancel only stores an atomic integer. All prctl options take
    // scalar arguments. Only this one-shot supervisor installs handlers.
    unsafe {
        for signal in [libc::SIGINT, libc::SIGTERM, libc::SIGHUP] {
            if libc::signal(signal, cancel as *const () as libc::sighandler_t) == libc::SIG_ERR {
                return Err(io::Error::last_os_error());
            }
        }
        if libc::prctl(libc::PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0 {
            return Err(io::Error::last_os_error());
        }
        if let Some(pid) = parent {
            if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM, 0, 0, 0) != 0 {
                return Err(io::Error::last_os_error());
            }
            if libc::getppid() as u32 != pid {
                return Err(io::Error::other("caller exited before tool launch"));
            }
        }
    }
    Ok(())
}

fn reap() -> io::Result<BTreeSet<i32>> {
    let start = Instant::now();
    let mut killed = BTreeSet::new();
    loop {
        // SAFETY: a null status pointer discards the exit code. The direct
        // child has been waited for; only this command's descendants remain.
        let result = unsafe { libc::waitpid(-1, std::ptr::null_mut(), libc::WNOHANG) };
        if result > 0 {
            continue;
        }
        if result < 0 {
            let error = io::Error::last_os_error();
            match error.raw_os_error() {
                Some(libc::ECHILD) => return Ok(killed),
                Some(libc::EINTR) => continue,
                _ => return Err(error),
            }
        }
        if start.elapsed() >= Duration::from_secs(5) {
            return Err(io::Error::other("cannot reap tool descendants"));
        }
        for value in fs::read_to_string("/proc/thread-self/children")?.split_whitespace() {
            let pid = value.parse::<i32>().map_err(io::Error::other)?;
            // SAFETY: we cannot lose an adopted child's PID until waitpid.
            if unsafe { libc::kill(pid, libc::SIGKILL) } == 0 {
                killed.insert(pid);
            }
        }
        std::thread::sleep(Duration::from_millis(5));
    }
}

fn sample(pid: u32, stats: &mut Resources) -> Option<()> {
    let limits = fs::read_to_string(format!("/proc/{pid}/limits")).ok()?;
    let status = fs::read_to_string(format!("/proc/{pid}/status")).ok()?;
    let stack = status
        .lines()
        .find_map(|l| l.strip_prefix("VmStk:"))?
        .split_whitespace()
        .next()?
        .parse::<u64>()
        .ok()?;
    let soft = limits
        .lines()
        .find_map(|l| l.strip_prefix("Max stack size"))?
        .split_whitespace()
        .next()?;
    let limit = if soft == "unlimited" {
        -1
    } else {
        soft.parse().ok()?
    };
    stats.samples += 1;
    stats.max_stack_map_kib = Some(stats.max_stack_map_kib.unwrap_or(0).max(stack));
    if !stats.stack_soft_bytes.contains(&limit) {
        stats.stack_soft_bytes.push(limit);
    }
    Some(())
}

pub(super) fn execute(
    command: &mut Command,
    timeout: Duration,
    sample_resources: bool,
    parent: Option<u32>,
) -> io::Result<Observation> {
    setup(parent)?;
    let mut report = Observation::default();
    // SAFETY: these are plain C output structures. Read only after success.
    unsafe {
        let mut stack = std::mem::zeroed();
        if libc::getrlimit(libc::RLIMIT_STACK, &mut stack) != 0 {
            return Err(io::Error::last_os_error());
        }
        report.stack_bytes = [stack.rlim_cur as i64, stack.rlim_max as i64];
    }
    // SAFETY: only async-signal-safe setsid runs between fork and exec.
    unsafe {
        command.pre_exec(|| {
            if libc::setsid() < 0 {
                Err(io::Error::last_os_error())
            } else {
                Ok(())
            }
        });
    }
    let mut child = match command.stdin(Stdio::null()).spawn() {
        Ok(child) => child,
        Err(error) => {
            report.launch_error = Some(error.to_string());
            return Ok(report);
        }
    };
    let start = Instant::now();
    let mut stats = Resources::default();
    let status = loop {
        let signal = CANCEL.load(Ordering::Relaxed);
        if signal != 0 {
            report.cancelled = Some(signal);
        }
        if let Some(status) = child.try_wait()? {
            break status;
        }
        let remaining = timeout.saturating_sub(start.elapsed());
        if signal != 0 || remaining.is_zero() {
            report.timeout = signal == 0;
            // SAFETY: the child is the process-group leader, not yet reaped.
            unsafe {
                libc::kill(-(child.id() as i32), libc::SIGKILL);
            }
            break child.wait()?;
        }
        if sample_resources {
            sample(child.id(), &mut stats);
        }
        std::thread::sleep(remaining.min(Duration::from_millis(5)));
    };
    report.returncode = status
        .code()
        .or_else(|| status.signal().map(|signal| -signal));
    report.orphan_pids = reap()?;
    if sample_resources {
        // SAFETY: this struct is filled by getrusage before being read.
        unsafe {
            let mut usage = std::mem::zeroed();
            if libc::getrusage(libc::RUSAGE_CHILDREN, &mut usage) != 0 {
                return Err(io::Error::last_os_error());
            }
            stats.peak_rss_kib = usage.ru_maxrss as i64;
        }
        report.resources = Some(stats);
    }
    Ok(report)
}
