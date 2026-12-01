from enum import Enum


class TaskStatus(Enum):
    WAITING = "waiting"  # 待执行
    PROCESSING = "processing"  # 执行中
    INPUT = "input"  # 等待用户输入
    INPUT_OVER = "input_over"  # 用户输入已完成
    SUCCESS = "success"  # 任务成功
    FAILED = "failed"  # 任务失败
