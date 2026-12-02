import subprocess

from .base import PsutilCollector


class LinuxCollector(PsutilCollector):
    DISK_PATH = "/"

    def commit_info(self) -> dict:
        meminfo = {}
        with open("/proc/meminfo") as fh:
            for line in fh:
                key, value = line.split(":", 1)
                meminfo[key] = int(value.split()[0]) * 1024  # kB -> bytes
        with open("/proc/sys/vm/overcommit_memory") as fh:
            overcommit_mode = fh.read().strip()

        commit, limit = meminfo["Committed_AS"], meminfo["CommitLimit"]
        return {
            "commit_gb": round(commit / (1024**3), 2),
            "commit_limit_gb": round(limit / (1024**3), 2),
            # CommitLimit은 overcommit_memory=2(엄격 모드)에서만 강제된다. 기본 모드에선
            # 커밋이 한도를 넘는 게 정상이라 비율이 의미 없으므로 None으로 둔다
            "commit_percent": round(commit / limit * 100, 1) if overcommit_mode == "2" else None,
        }

    def read_recent_logs(self, n: int = 50) -> list[str]:
        try:
            result = subprocess.run(
                ["journalctl", "-n", str(n), "--no-pager"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return result.stdout.splitlines()
        except (FileNotFoundError, subprocess.SubprocessError):
            return []

    def check_service_status(self, service_name: str) -> dict:
        try:
            result = subprocess.run(
                [
                    "systemctl",
                    "show",
                    service_name,
                    "--property=LoadState,ActiveState,SubState,NRestarts,ActiveEnterTimestamp",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (FileNotFoundError, subprocess.SubprocessError):
            return {"service": service_name, "status": "unknown"}

        props = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if props.get("LoadState") == "not-found":
            return {"service": service_name, "status": "not_found"}
        return {
            "service": service_name,
            "status": props.get("ActiveState", "unknown"),
            "sub_state": props.get("SubState"),
            "restart_count": int(props["NRestarts"]) if props.get("NRestarts", "").isdigit() else None,
            "active_since": props.get("ActiveEnterTimestamp") or None,
        }
