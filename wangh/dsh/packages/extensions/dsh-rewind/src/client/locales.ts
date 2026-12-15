/** `dsh-rewind` namespace dictionaries for the client plugin. */

/** English dictionary — the canonical key set (the harness fallback language). */
export const en = {
  'command.rewindLabel': 'Rewind',
  'command.undoLabel': 'Undo',
  'command.description': 'Rewind the conversation to a previous message',
  'command.undoDescription': 'Alias of /rewind',
  'button.title': 'Rewind',
  'button.aria': 'Rewind to this message',
  'button.retract.aria': 'Rewind to this pending message',
  'popover.title': 'Rewind to this message',
  'popover.noText': '(no text)',
  'popover.chat': 'Rewind conversation only',
  'popover.chat.hint': 'Context only; workspace untouched',
  'popover.confirm': 'Confirm rewind',
  'error.head-changed': 'The conversation changed; review the target again.',
  'error.turn-running': 'A turn is still running; stop it and try again.',
  'error.commit-in-flight': 'A rewind is already running for this conversation.',
  'error.internal': 'The rewind could not be completed.',
  'popover.back': 'Back',
  'popover.retract.title': 'Rewind to this pending message',
  'popover.retract.target': 'Pending · {preview}',
  'popover.retract.hint': 'Retracts this pending message and the ones after it, without interrupting the run',
  'popover.cancel': 'Cancel',
} satisfies Record<string, string>

/** The dsh-rewind namespace key union. */
export type RewindKey = keyof typeof en

declare module '@deepseek-ai/dsh-client-ui-slots/client' {
  interface LocaleNamespaceMap {
    /** The in-place rewind controls' copy. */
    'dsh-rewind': RewindKey
  }
}

/** Chinese dictionary, checked complete against the en key set. */
export const zh: Record<RewindKey, string> = {
  'command.rewindLabel': '回退',
  'command.undoLabel': '撤销',
  'command.description': '把对话回退到之前的某条消息',
  'command.undoDescription': '/rewind 的别名',
  'button.title': '回退',
  'button.aria': '回退到此消息',
  'button.retract.aria': '回退到此插话消息',
  'popover.title': '回退到这条消息',
  'popover.noText': '（无文本）',
  'popover.chat': '仅回退对话',
  'popover.chat.hint': '仅回退上下文，不动工作区文件',
  'popover.confirm': '确认回退',
  'error.head-changed': '会话已变化，请重新确认目标。',
  'error.turn-running': '本轮仍在运行，请停止后重试。',
  'error.commit-in-flight': '该会话已有一次回退正在执行。',
  'error.internal': '回退未能完成。',
  'popover.back': '返回',
  'popover.retract.title': '回退到这条插话消息',
  'popover.retract.target': '插话中 · {preview}',
  'popover.retract.hint': '撤回这条及之后的插话消息，不打断当前生成',
  'popover.cancel': '取消',
}

/** Japanese dictionary, checked complete against the en key set. */
export const ja: Record<RewindKey, string> = {
  'command.rewindLabel': '巻き戻し',
  'command.undoLabel': '元に戻す',
  'command.description': '会話を以前のメッセージまで巻き戻します',
  'command.undoDescription': '/rewind のエイリアス',
  'button.title': '巻き戻し',
  'button.aria': 'このメッセージまで巻き戻す',
  'button.retract.aria': 'この保留中のメッセージまで巻き戻す',
  'popover.title': 'このメッセージまで巻き戻す',
  'popover.noText': '（テキストなし）',
  'popover.chat': '会話のみ巻き戻す',
  'popover.chat.hint': 'コンテキストのみ対象で、ワークスペースは変更しません',
  'popover.confirm': '巻き戻しを実行',
  'error.head-changed': '会話が変化しました。対象を確認し直してください。',
  'error.turn-running': 'ターンが実行中です。停止してから再試行してください。',
  'error.commit-in-flight': 'この会話ではすでに巻き戻しが実行中です。',
  'error.internal': '巻き戻しを完了できませんでした。',
  'popover.back': '戻る',
  'popover.retract.title': 'この保留中のメッセージまで巻き戻す',
  'popover.retract.target': '保留中 · {preview}',
  'popover.retract.hint': 'この保留中のメッセージとそれ以降を撤回します。現在の生成は中断しません',
  'popover.cancel': 'キャンセル',
}

/** Spanish dictionary, checked complete against the en key set. */
export const es: Record<RewindKey, string> = {
  'command.rewindLabel': 'Rebobinar',
  'command.undoLabel': 'Deshacer',
  'command.description': 'Rebobinar la conversación a un mensaje anterior',
  'command.undoDescription': 'Alias de /rewind',
  'button.title': 'Rebobinar',
  'button.aria': 'Rebobinar hasta este mensaje',
  'button.retract.aria': 'Rebobinar hasta este mensaje pendiente',
  'popover.title': 'Rebobinar hasta este mensaje',
  'popover.noText': '(sin texto)',
  'popover.chat': 'Rebobinar solo la conversación',
  'popover.chat.hint': 'Solo el contexto; el espacio de trabajo no se modifica',
  'popover.confirm': 'Confirmar rebobinado',
  'error.head-changed': 'La conversación cambió; revisa el objetivo de nuevo.',
  'error.turn-running': 'Un turno sigue en ejecución; deténlo e inténtalo de nuevo.',
  'error.commit-in-flight': 'Ya hay un retroceso en curso en esta conversación.',
  'error.internal': 'No se pudo completar el retroceso.',
  'popover.back': 'Atrás',
  'popover.retract.title': 'Rebobinar hasta este mensaje pendiente',
  'popover.retract.target': 'Pendiente · {preview}',
  'popover.retract.hint': 'Retira este mensaje pendiente y los siguientes, sin interrumpir la ejecución',
  'popover.cancel': 'Cancelar',
}

/** French dictionary, checked complete against the en key set. */
export const fr: Record<RewindKey, string> = {
  'command.rewindLabel': 'Rembobiner',
  'command.undoLabel': 'Annuler',
  'command.description': 'Rembobiner la conversation à un message antérieur',
  'command.undoDescription': 'Alias de /rewind',
  'button.title': 'Rembobiner',
  'button.aria': 'Rembobiner jusqu’à ce message',
  'button.retract.aria': 'Rembobiner jusqu’à ce message en attente',
  'popover.title': 'Rembobiner jusqu’à ce message',
  'popover.noText': '(sans texte)',
  'popover.chat': 'Rembobiner la conversation uniquement',
  'popover.chat.hint': 'Contexte uniquement ; l’espace de travail reste intact',
  'popover.confirm': 'Confirmer le rembobinage',
  'error.head-changed': 'La conversation a changé ; vérifiez à nouveau la cible.',
  'error.turn-running': 'Un tour est encore en cours ; arrêtez-le et réessayez.',
  'error.commit-in-flight': 'Un retour est déjà en cours dans cette conversation.',
  'error.internal': 'Le rembobinage n’a pas pu être terminé.',
  'popover.back': 'Retour',
  'popover.retract.title': 'Rembobiner jusqu’à ce message en attente',
  'popover.retract.target': 'En attente · {preview}',
  'popover.retract.hint': 'Retire ce message en attente et les suivants, sans interrompre l’exécution',
  'popover.cancel': 'Annuler',
}

/** German dictionary, checked complete against the en key set. */
export const de: Record<RewindKey, string> = {
  'command.rewindLabel': 'Zurückspulen',
  'command.undoLabel': 'Rückgängig',
  'command.description': 'Unterhaltung auf eine frühere Nachricht zurückspulen',
  'command.undoDescription': 'Alias von /rewind',
  'button.title': 'Zurückspulen',
  'button.aria': 'Bis zu dieser Nachricht zurückspulen',
  'button.retract.aria': 'Bis zu dieser ausstehenden Nachricht zurückspulen',
  'popover.title': 'Bis zu dieser Nachricht zurückspulen',
  'popover.noText': '(kein Text)',
  'popover.chat': 'Nur Unterhaltung zurückspulen',
  'popover.chat.hint': 'Nur Kontext; Arbeitsbereich bleibt unverändert',
  'popover.confirm': 'Zurückspulen bestätigen',
  'error.head-changed': 'Die Unterhaltung hat sich geändert; prüfe das Ziel erneut.',
  'error.turn-running': 'Ein Durchlauf läuft noch; stoppe ihn und versuche es erneut.',
  'error.commit-in-flight': 'Für diese Unterhaltung läuft bereits ein Rücksprung.',
  'error.internal': 'Der Rückspulvorgang konnte nicht abgeschlossen werden.',
  'popover.back': 'Zurück',
  'popover.retract.title': 'Bis zu dieser ausstehenden Nachricht zurückspulen',
  'popover.retract.target': 'Ausstehend · {preview}',
  'popover.retract.hint': 'Zieht diese ausstehende Nachricht und alle folgenden zurück, ohne den Lauf zu unterbrechen',
  'popover.cancel': 'Abbrechen',
}

/** Russian dictionary, checked complete against the en key set. */
export const ru: Record<RewindKey, string> = {
  'command.rewindLabel': 'Откатить',
  'command.undoLabel': 'Отменить',
  'command.description': 'Откатить беседу к более раннему сообщению',
  'command.undoDescription': 'Псевдоним /rewind',
  'button.title': 'Откатить',
  'button.aria': 'Откатить к этому сообщению',
  'button.retract.aria': 'Откатить к этому ожидающему сообщению',
  'popover.title': 'Откатить к этому сообщению',
  'popover.noText': '(нет текста)',
  'popover.chat': 'Откатить только беседу',
  'popover.chat.hint': 'Только контекст; рабочая область не изменяется',
  'popover.confirm': 'Подтвердить откат',
  'error.head-changed': 'Диалог изменился; проверьте цель ещё раз.',
  'error.turn-running': 'Ход ещё выполняется; остановите его и повторите попытку.',
  'error.commit-in-flight': 'В этом диалоге уже выполняется откат.',
  'error.internal': 'Не удалось завершить откат.',
  'popover.back': 'Назад',
  'popover.retract.title': 'Откатить к этому ожидающему сообщению',
  'popover.retract.target': 'Ожидает · {preview}',
  'popover.retract.hint': 'Отзывает это ожидающее сообщение и последующие, не прерывая выполнение',
  'popover.cancel': 'Отмена',
}

/** Brazilian Portuguese dictionary, checked complete against the en key set. */
export const pt: Record<RewindKey, string> = {
  'command.rewindLabel': 'Rebobinar',
  'command.undoLabel': 'Desfazer',
  'command.description': 'Rebobinar a conversa para uma mensagem anterior',
  'command.undoDescription': 'Alias de /rewind',
  'button.title': 'Rebobinar',
  'button.aria': 'Rebobinar até esta mensagem',
  'button.retract.aria': 'Rebobinar até esta mensagem pendente',
  'popover.title': 'Rebobinar até esta mensagem',
  'popover.noText': '(sem texto)',
  'popover.chat': 'Rebobinar apenas a conversa',
  'popover.chat.hint': 'Apenas o contexto; o espaço de trabalho não é alterado',
  'popover.confirm': 'Confirmar rebobinamento',
  'error.head-changed': 'A conversa mudou; revise o destino novamente.',
  'error.turn-running': 'Um turno ainda está em execução; pare-o e tente novamente.',
  'error.commit-in-flight': 'Já existe um retrocesso em andamento nesta conversa.',
  'error.internal': 'Não foi possível concluir o retrocesso.',
  'popover.back': 'Voltar',
  'popover.retract.title': 'Rebobinar até esta mensagem pendente',
  'popover.retract.target': 'Pendente · {preview}',
  'popover.retract.hint': 'Retira esta mensagem pendente e as seguintes, sem interromper a execução',
  'popover.cancel': 'Cancelar',
}

/**
 * Every dictionary this plugin ships, canonical first. Registration takes this
 * map as a whole, so shipping another language is one dictionary above plus one
 * entry here — no wiring change in `index.ts`.
 */
export const CLIENT_DICTS = { en, zh, ja, es, fr, de, ru, pt }
