/** Client-safe event declarations owned by the Skill domain. */
import type { SessionId } from '@deepseek-ai/dsh-session/types'

declare module '@deepseek-ai/cordis' {
  interface Events {
    /**
     * One session committed a different enabled Skill set to its durable log.
     * @mode emit
     * @param sessionId - the session whose Skill selection changed.
     */
    'skills/selected'(sessionId: SessionId): void
  }
}

export {}
