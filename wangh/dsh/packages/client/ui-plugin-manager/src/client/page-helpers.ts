/** Pure operations shared by synchronous management actions and the deferred page. */
import { rowConfigKey } from './config-ledger.ts'
import { failedChange, pendingUpdateBuilds, bundleBusy, installable, updateCandidate, asksMirror, githubRecoveryRegistry, isInstallPending, offeredRegistries, rowKey } from './manager-store.ts'
import { managementText, noticeText, packageText, registryText, restartText, rowText } from './presentation.ts'
import { bundleDetailKey } from './detail-store.ts'
import { INSTALL_GIT_EXAMPLE, INSTALL_PATH_EXAMPLE } from './locales.ts'
import { DESKTOP_ONLY_BUNDLES, EXTENSION_BUNDLES, HIDDEN_BUNDLES, MORE_BUNDLES } from '@deepseek-ai/dsh-official-bundles'

/** Page operations resolved from this plugin's already materialized client entry. */
export const pluginManagerPageHelpers = {
  bundleDetailKey, failedChange, pendingUpdateBuilds, bundleBusy, installable, updateCandidate, asksMirror, githubRecoveryRegistry, isInstallPending, offeredRegistries, rowKey,
  managementText, noticeText, packageText, registryText, restartText, rowText, rowConfigKey,
  INSTALL_GIT_EXAMPLE, INSTALL_PATH_EXAMPLE,
  DESKTOP_ONLY_BUNDLES, EXTENSION_BUNDLES, HIDDEN_BUNDLES, MORE_BUNDLES,
}

/** Shared operation arguments accepted by the deferred page factory. */
export type PluginManagerPageHelpers = typeof pluginManagerPageHelpers
