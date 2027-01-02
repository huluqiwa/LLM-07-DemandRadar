"""ORM 模型包。导入本包即把所有表注册进 `Base.metadata`。"""

from app.models.base import Base
from app.models.catalog import Category, DemandProbe, Evidence, Product, RawReview, SuggestTerm
from app.models.evidence_tags import EvidenceTag, EvidenceTagProcessed
from app.models.metrics import Snapshot
from app.models.search import IntentTerm
from app.models.tasks import DailyUpdateLog, NotificationChannel, TaskRun, TaskState
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme, ThemeCandidate
from app.models.users import (
    AppUser,
    ExportLog,
    ExportShare,
    Favorite,
    Feedback,
    OnDemandItem,
    OnDemandJob,
    SearchLog,
    UserSession,
    Watch,
    WatchHit,
    WatchKeyword,
)

__all__ = [
    "AppUser",
    "Base",
    "Category",
    "Cluster",
    "ClusterEvidence",
    "ClusterVersion",
    "DemandProbe",
    "Evidence",
    "EvidenceTag",
    "EvidenceTagProcessed",
    "ExportLog",
    "ExportShare",
    "Favorite",
    "Feedback",
    "IntentTerm",
    "Product",
    "RawReview",
    "SearchLog",
    "Snapshot",
    "SuggestTerm",
    "DailyUpdateLog",
    "NotificationChannel",
    "OnDemandItem",
    "OnDemandJob",
    "TaskRun",
    "TaskState",
    "Theme",
    "ThemeCandidate",
    "UserSession",
    "Watch",
    "WatchHit",
    "WatchKeyword",
]
