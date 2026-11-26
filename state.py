"""全局摘录的暂停和单任务状态（纯逻辑，可单测）。"""

IDLE, BUSY = "idle", "busy"


class TriggerState:
    def __init__(self):
        self.state = IDLE
        self.paused = False

    def begin(self) -> bool:
        """空闲且未暂停时，允许一个摘录任务开始。"""
        if self.paused or self.state == BUSY:
            return False
        self.state = BUSY
        return True

    def finish(self) -> None:
        """摘录任务结束后恢复空闲，保留暂停设置。"""
        self.state = IDLE
