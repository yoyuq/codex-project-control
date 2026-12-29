"""Portable path names and Windows no-reparse reads.

The enclosing state/exchange directories must remain supervisor-controlled.
These checks are not a sandbox or a defense against hostile same-account owners.
"""
import os
from pathlib import Path, PurePosixPath
import re
import stat


def ordinary_component(part):
    # Win32 honors device names even with an extension, and ADS syntax
    # can address an alternate stream instead of the explicitly named file.
    stem=part.split('.',1)[0].rstrip(' .')
    return (bool(part) and ':' not in part and not part.endswith(('.', ' '))
            and not re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])',stem,re.I))


def portable_name(path):
    return all(ordinary_component(part) for part in PurePosixPath(path).parts)


def no_aliases(paths):
    """Reject sibling/ancestor spelling collisions on case-insensitive hosts."""
    seen={}
    for path in paths:
        parts=PurePosixPath(path).parts
        for i in range(1,len(parts)+1):
            actual='/'.join(parts[:i]);folded=actual.casefold()
            if seen.setdefault(folded,actual)!=actual:
                return False
    return True


def reject_reparse(path):
    """Inspect original path components before resolve() hides junctions."""
    if os.name!='nt':return
    p=Path(os.path.abspath(path))
    for item in reversed((p,*p.parents)):
        # Drive roots are legitimate; NT device paths and UNC are not necessary.
        if str(item).startswith('\\\\'):
            raise ValueError('local non-device Windows paths required')
        if item.name and not ordinary_component(item.name):
            raise ValueError('Windows device names, alternate streams and trailing aliases are rejected')
        try:info=item.lstat()
        except FileNotFoundError:continue
        if getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Windows reparse points are not accepted in exchange/state paths')


def regular_fd(path):
    if os.name!='nt':
        return os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)|getattr(os,'O_BINARY',0))
    # Open the final object itself, never follow a final reparse point. Holding
    # the handle with read-only sharing prevents in-place changes while reading.
    import ctypes
    from ctypes import wintypes as w
    import msvcrt
    reject_reparse(path)
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.CreateFileW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE];k.CreateFileW.restype=w.HANDLE
    k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
    handle=k.CreateFileW(os.path.abspath(path),0x80000000,1,None,3,0x00200000,None)
    if handle==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except BaseException:
        k.CloseHandle(handle);raise
    try:
        info=os.fstat(fd)
        if getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Windows reparse point is not an ordinary exchange file')
        reject_reparse(path)
    except BaseException:
        os.close(fd);raise
    return fd
