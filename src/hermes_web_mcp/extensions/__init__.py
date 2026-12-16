"""Extensions package."""

from .manager import (
    ExtensionManager,
    ExtensionConfig,
    UserscriptConfig,
    PermissionPolicy,
    PermissionPolicyManager,
    DownloadManager,
    StoragePolicyEnforcer,
    extension_manager,
    permission_policy_manager,
    load_extensions,
    inject_userscripts,
    apply_permission_policy,
    apply_download_policy,
    enforce_storage_policy,
    get_storage_usage,
    init_default_policies,
)

__all__ = [
    "ExtensionManager",
    "ExtensionConfig",
    "UserscriptConfig",
    "PermissionPolicy",
    "PermissionPolicyManager",
    "DownloadManager",
    "StoragePolicyEnforcer",
    "extension_manager",
    "permission_policy_manager",
    "load_extensions",
    "inject_userscripts",
    "apply_permission_policy",
    "apply_download_policy",
    "enforce_storage_policy",
    "get_storage_usage",
    "init_default_policies",
]
