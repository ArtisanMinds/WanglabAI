/** English card frame, fallback and settings copy. */
export const en = {
  expandBrief: 'Show more', collapseBrief: 'Show less',
  dismiss: 'Not now', dismissed: 'Dismissed',
  unavailable: 'This action is unavailable.',
  transport: 'Could not confirm the result. Reconnect and check the card before retrying.',
  'settings.title': 'Personalized recommendations',
  'settings.description': 'Shows personalized recommendations below WanglabAI answers',
  'settings.details': 'When you want a page or small tool you can keep, it proposes a new personalized page, built in the background after you click Create.',
  'settings.detailsLabel': 'About personalized recommendations',
  'settings.error': 'Could not save. Please try again.',
}

/** Keys shared by every dictionary. */
export type ActionCardKey = keyof typeof en

/** Chinese card frame, fallback and settings copy. */
export const zh: Record<ActionCardKey, string> = {
  expandBrief: '展开', collapseBrief: '收起',
  dismiss: '暂不需要', dismissed: '已忽略',
  unavailable: '暂时无法执行',
  transport: '暂时无法确认结果，请重新连接并查看卡片状态后再重试',
  'settings.title': '个性化推荐',
  'settings.description': '在 WanglabAI 的回答下方展示个性化推荐',
  'settings.details': '想要能长期使用的页面或小工具时，提议新增个性化页面，点击创建后在后台生成。',
  'settings.detailsLabel': '个性化推荐说明',
  'settings.error': '保存失败，请重试',
}

/** Japanese card frame, fallback and settings copy. */
export const ja: Record<ActionCardKey, string> = {
  expandBrief: 'すべて表示', collapseBrief: '折りたたむ',
  dismiss: '今はしない', dismissed: '却下済み',
  unavailable: 'この操作は利用できません。',
  transport: '結果を確認できませんでした。再接続してカードを確認してから再試行してください。',
  'settings.title': 'パーソナライズされたおすすめ',
  'settings.description': 'WanglabAI に対するあなた個人のニーズに合わせて、回答の下におすすめカードを表示します',
  'settings.details': '長く使えるページや小さなツールが欲しいときは新しいパーソナルページを提案し、「作成」をクリックするとバックグラウンドで生成します。',
  'settings.detailsLabel': 'パーソナライズされたおすすめについて',
  'settings.error': '保存できませんでした。再試行してください。',
}

/** Spanish card frame, fallback and settings copy. */
export const es: Record<ActionCardKey, string> = {
  expandBrief: 'Mostrar más', collapseBrief: 'Mostrar menos',
  dismiss: 'Ahora no', dismissed: 'Descartado',
  unavailable: 'Esta acción no está disponible.',
  transport: 'No se pudo confirmar el resultado. Vuelve a conectarte y revisa la tarjeta antes de reintentar.',
  'settings.title': 'Recomendaciones personalizadas',
  'settings.description': 'Muestra tarjetas de recomendación debajo de la respuesta para tus necesidades personalizadas en WanglabAI',
  'settings.details': 'Cuando quieres una página o una pequeña herramienta para conservar, propone una nueva página personalizada, que se genera en segundo plano al hacer clic en Crear.',
  'settings.detailsLabel': 'Acerca de las recomendaciones personalizadas',
  'settings.error': 'No se pudo guardar. Por favor inténtalo de nuevo.',
}

/** French card frame, fallback and settings copy. */
export const fr: Record<ActionCardKey, string> = {
  expandBrief: 'Afficher plus', collapseBrief: 'Afficher moins',
  dismiss: 'Pas maintenant', dismissed: 'Ignoré',
  unavailable: "Cette action n'est pas disponible.",
  transport: 'Impossible de confirmer le résultat. Reconnectez-vous et vérifiez la carte avant de réessayer.',
  'settings.title': 'Recommandations personnalisées',
  'settings.description': 'Affiche des cartes de recommandation sous la réponse pour vos besoins personnalisés dans WanglabAI',
  'settings.details': 'Lorsque vous voulez une page ou un petit outil à conserver, propose une nouvelle page personnalisée, générée en arrière-plan après un clic sur Créer.',
  'settings.detailsLabel': 'À propos des recommandations personnalisées',
  'settings.error': "Impossible d'enregistrer. Veuillez réessayer.",
}

/** German card frame, fallback and settings copy. */
export const de: Record<ActionCardKey, string> = {
  expandBrief: 'Mehr anzeigen', collapseBrief: 'Weniger anzeigen',
  dismiss: 'Nicht jetzt', dismissed: 'Verworfen',
  unavailable: 'Diese Aktion ist nicht verfügbar.',
  transport: 'Das Ergebnis konnte nicht bestätigt werden. Verbinden Sie sich erneut und prüfen Sie die Karte, bevor Sie es erneut versuchen.',
  'settings.title': 'Personalisierte Empfehlungen',
  'settings.description': 'Zeigt für Ihre individuellen Anforderungen an WanglabAI Empfehlungskarten unter der Antwort an',
  'settings.details': 'Wenn Sie eine Seite oder ein kleines Tool zur dauerhaften Nutzung möchten, wird eine neue personalisierte Seite vorgeschlagen, die nach einem Klick auf Erstellen im Hintergrund erstellt wird.',
  'settings.detailsLabel': 'Über personalisierte Empfehlungen',
  'settings.error': 'Konnte nicht gespeichert werden. Bitte versuchen Sie es erneut.',
}

/** Russian card frame, fallback and settings copy. */
export const ru: Record<ActionCardKey, string> = {
  expandBrief: 'Показать больше', collapseBrief: 'Показать меньше',
  dismiss: 'Не сейчас', dismissed: 'Отклонено',
  unavailable: 'Это действие недоступно.',
  transport: 'Не удалось подтвердить результат. Переподключитесь и проверьте карточку перед повторной попыткой.',
  'settings.title': 'Персональные рекомендации',
  'settings.description': 'Показывает карточки рекомендаций под ответом с учетом ваших индивидуальных потребностей в WanglabAI',
  'settings.details': 'Когда вам нужна страница или небольшой инструмент для постоянного использования, предлагает новую персональную страницу, которая создается в фоне после нажатия «Создать».',
  'settings.detailsLabel': 'О персональных рекомендациях',
  'settings.error': 'Не удалось сохранить. Пожалуйста, попробуйте еще раз.',
}

/** Portuguese card frame, fallback and settings copy. */
export const pt: Record<ActionCardKey, string> = {
  expandBrief: 'Mostrar mais', collapseBrief: 'Mostrar menos',
  dismiss: 'Agora não', dismissed: 'Dispensado',
  unavailable: 'Esta ação não está disponível.',
  transport: 'Não foi possível confirmar o resultado. Reconecte-se e verifique o cartão antes de tentar novamente.',
  'settings.title': 'Recomendações personalizadas',
  'settings.description': 'Mostra cartões de recomendação abaixo da resposta para suas necessidades personalizadas no WanglabAI',
  'settings.details': 'Quando você quer uma página ou uma pequena ferramenta para manter, propõe uma nova página personalizada, gerada em segundo plano depois que você clica em Criar.',
  'settings.detailsLabel': 'Sobre as recomendações personalizadas',
  'settings.error': 'Não foi possível salvar. Por favor, tente novamente.',
}
