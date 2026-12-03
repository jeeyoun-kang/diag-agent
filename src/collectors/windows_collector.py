import ctypes
from ctypes import wintypes

import psutil

from .base import PsutilCollector


class _PerformanceInformation(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", wintypes.DWORD),
        ("ProcessCount", wintypes.DWORD),
        ("ThreadCount", wintypes.DWORD),
    ]


class WindowsCollector(PsutilCollector):
    DISK_PATH = "C:\\"

    def commit_info(self) -> dict:
        # 커밋 한도 = 램 + 페이지파일. 한도에 닿으면 새 메모리 할당이 실패한다
        info = _PerformanceInformation()
        info.cb = ctypes.sizeof(info)
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
            raise ctypes.WinError()
        commit = info.CommitTotal * info.PageSize
        limit = info.CommitLimit * info.PageSize
        return {
            "commit_gb": round(commit / (1024**3), 2),
            "commit_limit_gb": round(limit / (1024**3), 2),
            "commit_percent": round(commit / limit * 100, 1),
        }

    def read_recent_logs(self, n: int = 50) -> list[str]:
        # 이벤트로그 연동(pywin32)은 후속 단계. 빈 리스트를 반환하면 에이전트가
        # "로그상 이상 없음"으로 오인하므로, 미지원임을 에러로 알린다.
        raise NotImplementedError("Windows 이벤트로그 조회는 아직 지원되지 않음 (로그 근거로 판단하지 말 것)")

    def check_service_status(self, service_name: str) -> dict:
        try:
            info = psutil.win_service_get(service_name).as_dict()
        except psutil.NoSuchProcess:
            return {"service": service_name, "status": "not_found"}
        return {
            "service": service_name,
            "status": info["status"],
            "start_type": info["start_type"],
            "pid": info["pid"],
            "display_name": info["display_name"],
        }
