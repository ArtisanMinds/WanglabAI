/** Native video labels and actionable server or browser playback failures. */
export const zh = {
  title: '视频',
  preview: '视频预览：{name}',
  loading: '正在加载视频…',
  retry: '重试',
  forbidden: '没有权限预览此视频',
  missing: '视频文件不存在',
  tooLarge: '此视频超过服务器允许的预览大小',
  network: '视频加载失败，请检查连接后重试',
  unsupported: '浏览器不支持此视频格式或编码',
  decode: '视频无法解码，文件可能损坏或编码不受支持',
} satisfies Record<string, string>

/** Video dictionary keys. */
export type VideoPreviewKey = keyof typeof zh

/** English labels matching the Chinese video dictionary. */
export const en = {
  title: 'Video',
  preview: 'Video preview: {name}',
  loading: 'Loading video…',
  retry: 'Retry',
  forbidden: 'You do not have permission to preview this video.',
  missing: 'The video file does not exist.',
  tooLarge: 'This video exceeds the server preview size limit.',
  network: 'The video could not load. Check your connection and retry.',
  unsupported: 'Your browser does not support this video format or codec.',
  decode: 'The video could not be decoded. It may be damaged or use an unsupported codec.',
} satisfies Record<VideoPreviewKey, string>

declare module '@deepseek-ai/dsh-client-ui-slots/client' {
  interface LocaleNamespaceMap {
    /** Native video playback, loading, and failure text. */
    sidebarVideo: VideoPreviewKey
  }
}
