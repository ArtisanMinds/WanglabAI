/** Locale-owned Excel preview controls and parser feedback. */
export const zh = {
  edit: "编辑",
  save: "保存",
  cancel: "取消",
  saving: "保存中…",
  failed: "保存失败。你的修改仍保留。",
  editHint: "编辑单元格内容和公式",
  conflict: "工作区中的同一单元格已更改。你的修改仍保留，请复制后取消编辑并重新打开。",
  groupedFormula: "此单元格属于共享或数组公式，请使用系统应用编辑。",
  protectedCell: "此工作表受保护，无法修改。",
  refreshUnsavedConfirm: '刷新将丢弃未保存的编辑。继续吗？',

  title: '表格', language: 'zh', loading: '文档渲染中...',
  invalid: '无法打开此表格。请检查文件格式、内容或密码保护。',
  tooLarge: '此表格超过预览大小限制。', timeout: '打开表格超时。请缩小文件后重试。',
  encoding: '无法识别此文本文件的编码。请另存为 UTF-8 或带 BOM 的 UTF-16 后重试。',
  formulaWarning: '此工作簿包含公式，显示结果可能缺失或不准确。',
  unsupportedNotice: '当前预览不支持此工作簿中的{features}。请使用系统应用打开，以获得完整体验。',
  charts: '图表', images: '图片', shapes: '形状', conditionalFormatting: '条件格式', featureSeparator: '、',
  retry: '重试',
} satisfies Record<string, string>

/** Excel preview dictionary keys. */
export type ExcelPreviewKey = keyof typeof zh

/** English Excel preview copy. */
export const en = {
  edit: "Edit",
  save: "Save",
  cancel: "Cancel",
  saving: "Saving…",
  failed: "Saving failed. Your changes are kept.",
  editHint: "Edit cell values and formulas",
  conflict: "The same cell changed in the workspace. Your changes are kept. Copy them, then cancel and reopen the file.",
  groupedFormula: "This cell belongs to a shared or array formula. Edit it in a desktop application.",
  protectedCell: "This worksheet is protected and cannot be edited.",
  refreshUnsavedConfirm: 'Refreshing will discard unsaved edits. Continue?',

  title: 'Spreadsheet', language: 'en', loading: 'Rendering document...',
  invalid: 'This spreadsheet could not be opened. Check its format, contents, or password protection.',
  tooLarge: 'This workbook exceeds the preview size limit.', timeout: 'Opening this workbook timed out. Try a smaller file.',
  encoding: 'This text encoding could not be read. Save the file as UTF-8 or UTF-16 with a BOM and retry.',
  formulaWarning: 'This workbook contains formulas. Displayed results may be missing or inaccurate.',
  unsupportedNotice: 'This preview does not support {features} in this workbook. Open it in a system application for the full experience.',
  charts: 'charts', images: 'images', shapes: 'shapes', conditionalFormatting: 'conditional formatting', featureSeparator: ', ',
  retry: 'Retry',
} satisfies Record<ExcelPreviewKey, string>

declare module '@deepseek-ai/dsh-client-ui-slots/client' {
  interface LocaleNamespaceMap {
    /** Excel preview status and third-party locale selection. */
    sidebarExcel: ExcelPreviewKey
  }
}

/** Japanese copy, checked against the English keys. */
export const ja = {
  edit: "編集",
  save: "保存",
  cancel: "キャンセル",
  saving: "保存中…",
  failed: "保存できませんでした。変更は保持されています。",
  editHint: "セルの値と数式を編集",
  conflict: "同じセルがワークスペースで変更されました。変更をコピーして編集をキャンセルし、ファイルを開き直してください。",
  groupedFormula: "このセルは共有数式または配列数式に属しています。デスクトップアプリで編集してください。",
  protectedCell: "このワークシートは保護されているため編集できません。",
  refreshUnsavedConfirm: '更新すると未保存の編集が失われます。続行しますか？',

  'title': 'スプレッドシート',
  'language': 'ja-JP',
  'loading': 'ドキュメントをレンダリング中...',
  'invalid': 'このスプレッドシートを開けませんでした。形式、内容、またはパスワード保護を確認してください。',
  'tooLarge': 'このブックはプレビューのサイズ上限を超えています。',
  'timeout': 'このブックを開く際にタイムアウトしました。より小さいファイルをお試しください。',
  'encoding': 'このテキストエンコーディングを読み取れませんでした。ファイルをBOM付きのUTF-8またはUTF-16で保存して再試行してください。',
  'formulaWarning': 'このブックには数式が含まれています。表示される結果が欠落または不正確な場合があります。',
  'unsupportedNotice': 'このプレビューはこのブックの{features}をサポートしていません。完全な表示にはシステムアプリケーションで開いてください。',
  'charts': 'グラフ',
  'images': '画像',
  'shapes': '図形',
  'conditionalFormatting': '条件付き書式',
  'featureSeparator': '、',
  'retry': '再試行',
} satisfies Record<keyof typeof en, string>

/** Spanish dictionary, checked against the English keys. */
export const es = {
  edit: "Editar",
  save: "Guardar",
  cancel: "Cancelar",
  saving: "Guardando…",
  failed: "No se pudo guardar. Se conservan los cambios.",
  editHint: "Editar valores y fórmulas",
  conflict: "La misma celda cambió en el espacio de trabajo. Copia tus cambios, cancela y vuelve a abrir el archivo.",
  groupedFormula: "Esta celda pertenece a una fórmula compartida o matricial. Edítala en una aplicación de escritorio.",
  protectedCell: "Esta hoja está protegida y no se puede editar.",
  refreshUnsavedConfirm: 'Actualizar descartará los cambios sin guardar. ¿Continuar?',

  title: 'Hoja de cálculo', language: 'en', loading: 'Representando documento...',
  invalid: 'Esta hoja de cálculo no se pudo abrir. Comprueba su formato, contenidos o protección con contraseña.',
  tooLarge: 'Este libro excede el límite de tamaño de vista previa.', timeout: 'Se agotó el tiempo de apertura de este libro. Pruebe con un archivo más pequeño.',
  encoding: 'Esta codificación de texto no se pudo leer. Guarde el archivo como UTF-8 o UTF-16 con una lista de materiales y vuelva a intentarlo.',
  formulaWarning: 'Este libro contiene fórmulas. Los resultados mostrados pueden faltar o ser inexactos.',
  unsupportedNotice: 'Esta vista previa no es compatible con {features} en este libro. Ábralo en una aplicación del sistema para disfrutar de la experiencia completa.',
  charts: 'gráficos', images: 'imágenes', shapes: 'formas', conditionalFormatting: 'formato condicional', featureSeparator: ', ',
  retry: 'Reintentar',
} satisfies Record<keyof typeof en, string>

/** French dictionary, checked against the English keys. */
export const fr = {
  edit: "Modifier",
  save: "Enregistrer",
  cancel: "Annuler",
  saving: "Enregistrement…",
  failed: "Échec de l’enregistrement. Vos modifications sont conservées.",
  editHint: "Modifier les valeurs et les formules",
  conflict: "La même cellule a changé dans l’espace de travail. Copiez vos modifications, annulez puis rouvrez le fichier.",
  groupedFormula: "Cette cellule appartient à une formule partagée ou matricielle. Modifiez-la dans une application de bureau.",
  protectedCell: "Cette feuille est protégée et ne peut pas être modifiée.",
  refreshUnsavedConfirm: 'Actualiser supprimera les modifications non enregistrées. Continuer ?',

  title: 'Feuille de calcul', language: 'en', loading: 'Rendu du document...',
  invalid: "Cette feuille de calcul n'a pas pu être ouverte. Vérifiez son format, son contenu ou sa protection par mot de passe.",
  tooLarge: "Ce classeur dépasse la limite de taille d'aperçu.", timeout: "L'ouverture de ce classeur a expiré. Essayez un fichier plus petit.",
  encoding: "Cet encodage de texte n'a pas pu être lu. Enregistrez le fichier au format UTF-8 ou UTF-16 avec une nomenclature et réessayez.",
  formulaWarning: 'Ce classeur contient des formules. Les résultats affichés peuvent être manquants ou inexacts.',
  unsupportedNotice: 'Cet aperçu ne prend pas en charge {features} dans ce classeur. Ouvrez-le dans une application système pour une expérience complète.',
  charts: 'graphiques', images: 'photos', shapes: 'formes', conditionalFormatting: 'mise en forme conditionnelle', featureSeparator: ', ',
  retry: 'Réessayer',
} satisfies Record<keyof typeof en, string>

/** German dictionary, checked against the English keys. */
export const de = {
  edit: "Bearbeiten",
  save: "Speichern",
  cancel: "Abbrechen",
  saving: "Wird gespeichert…",
  failed: "Speichern fehlgeschlagen. Ihre Änderungen bleiben erhalten.",
  editHint: "Zellwerte und Formeln bearbeiten",
  conflict: "Dieselbe Zelle wurde im Arbeitsbereich geändert. Kopieren Sie Ihre Änderungen, brechen Sie ab und öffnen Sie die Datei erneut.",
  groupedFormula: "Diese Zelle gehört zu einer gemeinsamen oder Matrixformel. Bearbeiten Sie sie in einer Desktop-Anwendung.",
  protectedCell: "Dieses Arbeitsblatt ist geschützt und kann nicht bearbeitet werden.",
  refreshUnsavedConfirm: 'Beim Aktualisieren gehen ungespeicherte Änderungen verloren. Fortfahren?',

  title: 'Tabellenkalkulation', language: 'en', loading: 'Dokument wird gerendert...',
  invalid: 'Diese Tabelle konnte nicht geöffnet werden. Überprüfen Sie Format, Inhalt oder Passwortschutz.',
  tooLarge: 'Diese Arbeitsmappe überschreitet die Größenbeschränkung für die Vorschau.', timeout: 'Beim Öffnen dieser Arbeitsmappe ist eine Zeitüberschreitung aufgetreten. Versuchen Sie es mit einer kleineren Datei.',
  encoding: 'Diese Textkodierung konnte nicht gelesen werden. Speichern Sie die Datei als UTF-8 oder UTF-16 mit einer Stückliste und versuchen Sie es erneut.',
  formulaWarning: 'Diese Arbeitsmappe enthält Formeln. Die angezeigten Ergebnisse fehlen möglicherweise oder sind ungenau.',
  unsupportedNotice: 'Diese Vorschau unterstützt {features} in dieser Arbeitsmappe nicht. Öffnen Sie es in einer Systemanwendung, um das volle Erlebnis zu genießen.',
  charts: 'Diagramme', images: 'Bilder', shapes: 'Formen', conditionalFormatting: 'bedingte Formatierung', featureSeparator: ', ',
  retry: 'Erneut versuchen',
} satisfies Record<keyof typeof en, string>

/** Russian dictionary, checked against the English keys. */
export const ru = {
  edit: "Изменить",
  save: "Сохранить",
  cancel: "Отмена",
  saving: "Сохранение…",
  failed: "Не удалось сохранить. Ваши изменения сохранены в редакторе.",
  editHint: "Изменение значений и формул",
  conflict: "Эта же ячейка изменена в рабочем пространстве. Скопируйте свои изменения, отмените редактирование и откройте файл снова.",
  groupedFormula: "Эта ячейка относится к общей формуле или формуле массива. Используйте настольное приложение.",
  protectedCell: "Этот лист защищён от изменений.",
  refreshUnsavedConfirm: 'Обновление отбросит несохранённые изменения. Продолжить?',

  title: 'электронная таблица', language: 'en', loading: 'Оформление документа...',
  invalid: 'Эту таблицу невозможно открыть. Проверьте его формат, содержимое или защиту паролем.',
  tooLarge: 'Размер этой книги превышает ограничение на размер предварительного просмотра.', timeout: 'Время открытия этой книги истекло. Попробуйте файл меньшего размера.',
  encoding: 'Эту текстовую кодировку невозможно прочитать. Сохраните файл как UTF-8 или UTF-16 со спецификацией и повторите попытку.',
  formulaWarning: 'В этой рабочей тетради есть формулы. Отображаемые результаты могут отсутствовать или быть неточными.',
  unsupportedNotice: 'Эта предварительная версия не поддерживает {features} в этой книге. Откройте его в системном приложении, чтобы получить полную информацию.',
  charts: 'графики', images: 'изображения', shapes: 'формы', conditionalFormatting: 'условное форматирование', featureSeparator: ', ',
  retry: 'Повторить',
} satisfies Record<keyof typeof en, string>

/** Portuguese dictionary, checked against the English keys. */
export const pt = {
  edit: "Editar",
  save: "Salvar",
  cancel: "Cancelar",
  saving: "Salvando…",
  failed: "Falha ao salvar. Suas alterações foram mantidas.",
  editHint: "Editar valores e fórmulas",
  conflict: "A mesma célula mudou no espaço de trabalho. Copie suas alterações, cancele e abra o arquivo novamente.",
  groupedFormula: "Esta célula pertence a uma fórmula compartilhada ou matricial. Edite-a em um aplicativo de desktop.",
  protectedCell: "Esta planilha está protegida e não pode ser editada.",
  refreshUnsavedConfirm: 'Atualizar descartará edições não salvas. Continuar?',

  title: 'Planilha', language: 'en', loading: 'Renderizando documento...',
  invalid: 'Não foi possível abrir esta planilha. Verifique seu formato, conteúdo ou proteção por senha.',
  tooLarge: 'Esta pasta de trabalho excede o limite de tamanho de visualização.', timeout: 'A abertura desta pasta de trabalho expirou. Experimente um arquivo menor.',
  encoding: 'Esta codificação de texto não pôde ser lida. Salve o arquivo como UTF-8 ou UTF-16 com uma BOM e tente novamente.',
  formulaWarning: 'Esta pasta de trabalho contém fórmulas. Os resultados exibidos podem estar ausentes ou imprecisos.',
  unsupportedNotice: 'Esta visualização não oferece suporte a {features} nesta pasta de trabalho. Abra-o em um aplicativo do sistema para ter uma experiência completa.',
  charts: 'gráficos', images: 'imagens', shapes: 'formas', conditionalFormatting: 'formatação condicional', featureSeparator: ', ',
  retry: 'Tentar novamente',
} satisfies Record<keyof typeof en, string>
