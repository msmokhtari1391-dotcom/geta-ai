# -*- coding: utf-8 -*-
"""Geta 2.0 Intelligence Core, Tool Registry, and Permission Center package."""

from geta_core.agent import AgentMode, AgentPlan, AgentReport, AgentStep, GetaAgentEngine
from geta_core.autopilot import AutopilotPlan, AutopilotReport, AutopilotStep, GetaAutopilot
from geta_core.config_schema import (
    DEFAULT_INTELLIGENCE_CONFIG,
    DEFAULT_PERMISSIONS_CONFIG,
    build_default_core_config,
    merge_core_config,
)
from geta_core.extensions import CORE_VERSION, ExtensionManifest, ExtensionRegistry, ExtensionValidator, parse_semver
from geta_core.intelligence import (
    ContextBuilder,
    GetaIntelligenceCore,
    IntelligenceRequest,
    IntelligenceResponse,
    IntentClassification,
    IntentRouter,
    ModelRouter,
    ModelSelection,
    PlanStep,
    ReasoningController,
    ResponseEngine,
    TaskPlanner,
    ToolSelectionEngine,
)
from geta_core.desktop2 import (
    ClipboardEntry,
    GetaAudioStudio,
    GetaClipboardPro,
    GetaDesktop2Hub,
    GetaFileSearch,
    GetaNetworkDoctor,
    GetaSpaces,
    GetaSpotlight,
)
from geta_core.live_context import GetaLiveContext, LiveContextSnapshot
from geta_core.logging_setup import AuditLogger, get_logger
from geta_core.memory import GetaMemoryStore, MemoryEntry, MemoryScope, contains_sensitive_secret
from geta_core.permissions import (
    PermissionCenter,
    PermissionDecision,
    PermissionLevel,
    PermissionScope,
)
from geta_core.registry import (
    GetaToolRegistry,
    ToolExecutionResult,
    ToolSpec,
    register_builtin_desktop_tools,
)
from geta_core.release import CrashReporter, DiagnosticsRunner, UpdateManager, VersionManager
from geta_core.security import SecurityAuditor, is_safe_subpath, protect_local_secret, unprotect_local_secret
from geta_core.sync import (
    SYNC_CATEGORIES,
    DeviceSession,
    GetaIdentityManager,
    GetaSyncEngine,
    SyncRecord,
    UnifiedIdentity,
)
from geta_core.vision import GetaVisionEngine, VisionAnalysisResult, WindowContext, read_foreground_window
from geta_core.voice2 import (
    SpeechBoundaryDetector,
    VoiceEvalReport,
    VoiceEvalSuite,
    VoicePipeline2,
    VoiceTurnResult,
    WakeDetectionResult,
    WakeWordGate,
)
from geta_core.web_v2_router import GetaWebV2Backend

__version__ = "2.0.0"

__all__ = [
    "__version__",
    "CORE_VERSION",
    "ExtensionManifest",
    "ExtensionValidator",
    "ExtensionRegistry",
    "parse_semver",
    "SecurityAuditor",
    "is_safe_subpath",
    "protect_local_secret",
    "unprotect_local_secret",
    "VersionManager",
    "UpdateManager",
    "CrashReporter",
    "DiagnosticsRunner",
    "AuditLogger",
    "get_logger",
    "DEFAULT_INTELLIGENCE_CONFIG",
    "DEFAULT_PERMISSIONS_CONFIG",
    "build_default_core_config",
    "merge_core_config",
    "PermissionCenter",
    "PermissionDecision",
    "PermissionLevel",
    "PermissionScope",
    "GetaToolRegistry",
    "ToolExecutionResult",
    "ToolSpec",
    "register_builtin_desktop_tools",
    "IntentRouter",
    "IntentClassification",
    "ModelRouter",
    "ModelSelection",
    "ContextBuilder",
    "TaskPlanner",
    "PlanStep",
    "ReasoningController",
    "ToolSelectionEngine",
    "ResponseEngine",
    "GetaIntelligenceCore",
    "IntelligenceRequest",
    "IntelligenceResponse",
    "MemoryScope",
    "MemoryEntry",
    "GetaMemoryStore",
    "contains_sensitive_secret",
    "WindowContext",
    "VisionAnalysisResult",
    "GetaVisionEngine",
    "read_foreground_window",
    "LiveContextSnapshot",
    "GetaLiveContext",
    "AgentMode",
    "AgentStep",
    "AgentPlan",
    "AgentReport",
    "GetaAgentEngine",
    "AutopilotStep",
    "AutopilotPlan",
    "AutopilotReport",
    "GetaAutopilot",
    "WakeDetectionResult",
    "WakeWordGate",
    "SpeechBoundaryDetector",
    "VoiceTurnResult",
    "VoicePipeline2",
    "VoiceEvalReport",
    "VoiceEvalSuite",
]
