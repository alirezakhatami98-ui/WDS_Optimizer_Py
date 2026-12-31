//! `CreateProcessW` with the Job Object and the inherited handles given as
//! process attributes. The child is a member of the job from its first
//! instruction, so there is no window between creation and assignment, and a
//! job that cannot be applied means no process is created.

use std::{
    collections::BTreeMap,
    ffi::{c_void, OsStr, OsString},
    io,
    mem::{size_of, size_of_val, zeroed},
    os::windows::{
        ffi::OsStrExt,
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
    },
    path::{Path, PathBuf},
    ptr::{null, null_mut},
    sync::Arc,
    time::Duration,
};

use windows_sys::Win32::{
    Foundation::{SetHandleInformation, HANDLE, HANDLE_FLAG_INHERIT, WAIT_OBJECT_0, WAIT_TIMEOUT},
    System::{
        JobObjects::{
            CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
            TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        },
        Threading::{
            CreateProcessW, DeleteProcThreadAttributeList, InitializeProcThreadAttributeList,
            UpdateProcThreadAttribute, WaitForSingleObject, CREATE_NO_WINDOW,
            CREATE_UNICODE_ENVIRONMENT, EXTENDED_STARTUPINFO_PRESENT, INFINITE,
            LPPROC_THREAD_ATTRIBUTE_LIST, PROCESS_INFORMATION, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
            PROC_THREAD_ATTRIBUTE_JOB_LIST, STARTF_USESTDHANDLES, STARTUPINFOEXW,
        },
    },
};

use super::{cmdline::append_argument, LaunchSpec, Launched};

pub struct ContainedProcess {
    process: OwnedHandle,
    // Closing the last handle to the job kills every process still in it.
    job: OwnedHandle,
}

impl ContainedProcess {
    /// Returns `true` once the direct child has exited. `None` waits forever.
    pub fn wait(&self, timeout: Option<Duration>) -> io::Result<bool> {
        let millis = timeout.map_or(INFINITE, |limit| {
            limit.as_millis().min(u128::from(INFINITE - 1)) as u32
        });
        // SAFETY: the process handle is owned by `self`.
        match unsafe { WaitForSingleObject(raw(&self.process), millis) } {
            WAIT_OBJECT_0 => Ok(true),
            WAIT_TIMEOUT => Ok(false),
            _ => Err(io::Error::last_os_error()),
        }
    }

    /// Terminate every process in the job, including descendants that are
    /// still running after the direct child exited.
    pub fn kill_tree(&self) -> io::Result<()> {
        // SAFETY: the job handle is owned by `self`.
        check(unsafe { TerminateJobObject(raw(&self.job), 1) })
    }
}

fn raw(handle: &impl AsRawHandle) -> HANDLE {
    handle.as_raw_handle() as HANDLE
}

fn check(result: i32) -> io::Result<()> {
    if result == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

fn create_job() -> io::Result<OwnedHandle> {
    // SAFETY: null security attributes and name are allowed; the returned
    // handle is checked and then owned exactly once.
    let handle = unsafe { CreateJobObjectW(null(), null()) };
    if handle.is_null() {
        return Err(io::Error::last_os_error());
    }
    let job = unsafe { OwnedHandle::from_raw_handle(handle as _) };
    // SAFETY: an all-zero limit structure is valid.
    let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    // SAFETY: the pointer and size describe `limits` for the whole call.
    check(unsafe {
        SetInformationJobObject(
            raw(&job),
            JobObjectExtendedLimitInformation,
            (&raw const limits).cast(),
            size_of_val(&limits) as u32,
        )
    })?;
    Ok(job)
}

/// An initialised process attribute list, deleted on drop.
struct AttributeList {
    buffer: Vec<usize>,
}

impl AttributeList {
    fn new(count: u32) -> io::Result<Self> {
        let mut bytes = 0;
        // SAFETY: the documented size query passes a null list.
        unsafe { InitializeProcThreadAttributeList(null_mut(), count, 0, &mut bytes) };
        let mut buffer = vec![0usize; bytes.div_ceil(size_of::<usize>())];
        // SAFETY: `buffer` is aligned and at least `bytes` long.
        check(unsafe {
            InitializeProcThreadAttributeList(buffer.as_mut_ptr().cast(), count, 0, &mut bytes)
        })?;
        Ok(Self { buffer })
    }

    fn as_ptr(&mut self) -> LPPROC_THREAD_ATTRIBUTE_LIST {
        self.buffer.as_mut_ptr().cast()
    }

    /// `value` must stay alive until the process has been created.
    fn set<T>(&mut self, attribute: u32, value: &[T]) -> io::Result<()> {
        // SAFETY: the list is initialised and `value` outlives its use.
        check(unsafe {
            UpdateProcThreadAttribute(
                self.as_ptr(),
                0,
                attribute as usize,
                value.as_ptr().cast::<c_void>(),
                size_of_val(value),
                null_mut(),
                null(),
            )
        })
    }
}

impl Drop for AttributeList {
    fn drop(&mut self) {
        // SAFETY: `new` only returns initialised lists.
        unsafe { DeleteProcThreadAttributeList(self.as_ptr()) };
    }
}

/// Resolve a bare program name through PATH only, never the current or
/// application directory that `CreateProcessW` would search first.
fn resolve_program(program: &OsStr) -> io::Result<PathBuf> {
    let path = Path::new(program);
    if path.components().count() > 1 || path.is_absolute() {
        return Ok(path.to_path_buf());
    }
    let mut file = path.to_path_buf();
    if file.extension().is_none() {
        file.set_extension("exe");
    }
    std::env::var_os("PATH")
        .iter()
        .flat_map(std::env::split_paths)
        .filter(|directory| directory.is_absolute())
        .map(|directory| directory.join(&file))
        .find(|candidate| candidate.is_file())
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "program was not found on PATH"))
}

fn wide(value: &OsStr) -> io::Result<Vec<u16>> {
    let units: Vec<u16> = value.encode_wide().collect();
    if units.contains(&0) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "process parameters cannot contain NUL",
        ));
    }
    Ok(units)
}

fn terminated(value: &OsStr) -> io::Result<Vec<u16>> {
    let mut units = wide(value)?;
    units.push(0);
    Ok(units)
}

/// The inherited environment plus overrides. Names compare without case.
fn environment_block(overrides: &[(OsString, OsString)]) -> io::Result<Vec<u16>> {
    let mut variables = BTreeMap::new();
    for (name, value) in std::env::vars_os().chain(overrides.iter().cloned()) {
        variables.insert(name.to_string_lossy().to_uppercase(), (name, value));
    }
    let mut block = Vec::new();
    for (name, value) in variables.values() {
        block.extend(wide(name)?);
        block.push(u16::from(b'='));
        block.extend(wide(value)?);
        block.push(0);
    }
    block.push(0);
    Ok(block)
}

pub fn launch(spec: &LaunchSpec) -> io::Result<Launched> {
    let program = resolve_program(&spec.program)?;
    let application = terminated(program.as_os_str())?;
    let mut command_line = Vec::new();
    append_argument(&mut command_line, &wide(program.as_os_str())?);
    for argument in &spec.args {
        append_argument(&mut command_line, &wide(argument)?);
    }
    command_line.push(0);
    let directory = terminated(spec.current_dir.as_os_str())?;
    let environment = environment_block(&spec.envs)?;

    let (child_stdin, stdin) = io::pipe()?;
    let (stdout, child_stdout) = io::pipe()?;
    let (stderr, child_stderr) = io::pipe()?;
    let inherited = [raw(&child_stdin), raw(&child_stdout), raw(&child_stderr)];
    for handle in inherited {
        // SAFETY: the handles are owned by the pipe ends above.
        check(unsafe { SetHandleInformation(handle, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) })?;
    }

    let job = create_job()?;
    let jobs = [raw(&job)];
    let mut attributes = AttributeList::new(2)?;
    attributes.set(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &inherited)?;
    attributes.set(PROC_THREAD_ATTRIBUTE_JOB_LIST, &jobs)?;

    // SAFETY: zero is a valid initial value for both structures.
    let mut startup: STARTUPINFOEXW = unsafe { zeroed() };
    let mut created: PROCESS_INFORMATION = unsafe { zeroed() };
    startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = inherited[0];
    startup.StartupInfo.hStdOutput = inherited[1];
    startup.StartupInfo.hStdError = inherited[2];
    startup.lpAttributeList = attributes.as_ptr();

    // SAFETY: every pointer refers to a NUL-terminated buffer or structure
    // that lives until the call returns.
    check(unsafe {
        CreateProcessW(
            application.as_ptr(),
            command_line.as_mut_ptr(),
            null(),
            null(),
            1,
            EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW,
            environment.as_ptr().cast(),
            directory.as_ptr(),
            &startup.StartupInfo,
            &mut created,
        )
    })?;

    // SAFETY: CreateProcessW returned two handles that we now own.
    let process = unsafe { OwnedHandle::from_raw_handle(created.hProcess as _) };
    drop(unsafe { OwnedHandle::from_raw_handle(created.hThread as _) });
    // Our copies of the child's pipe ends must close so that EOF is seen.
    drop((child_stdin, child_stdout, child_stderr));

    Ok(Launched {
        process: Arc::new(ContainedProcess { process, job }),
        stdin: Box::new(stdin),
        stdout: Box::new(stdout),
        stderr: Box::new(stderr),
    })
}
