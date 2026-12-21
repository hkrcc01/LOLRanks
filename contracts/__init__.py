"""Windows 采集器与 Ubuntu 排行榜系统共用的数据协议。"""

from .models import MatchRecord, ParticipantRecord, SCHEMA_VERSION

__all__ = ["MatchRecord", "ParticipantRecord", "SCHEMA_VERSION"]
