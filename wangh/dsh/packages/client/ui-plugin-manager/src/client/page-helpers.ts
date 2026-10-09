/** Pure operations shared by synchronous management actions and the deferred page. */
import { rowConfigKey } from './config-ledger.ts'
import { asksMirror, githubRecoveryRegistry, isInstallPending, offeredRegistries, rowKey } from './manager-store.ts'
import { managementText, noticeText, packageText, registryText, rowText } from './presentation.ts'
import { INSTALL_GIT_EXAMPLE, INSTALL_PATH_EXAMPLE } from './locales.ts'

/** Page operations resolved from this plugin's already materialized client entry. */
export const pluginManagerPageHelpers = {
  asksMirror, githubRecoveryRegistry, isInstallPending, offeredRegistries, rowKey,
  managementText, noticeText, packageText, registryText, rowText, rowConfigKey,
  INSTALL_GIT_EXAMPLE, INSTALL_PATH_EXAMPLE,
}

/** Shared operation arguments accepted by the deferred page factory. */
export type PluginManagerPageHelpers = typeof pluginManagerPageHelpers
