# 更新日志

## [0.1.1] - 2026.03.07

### Removed

- 移除搜索弹窗中的"开始新对话"等 Actions 区域，避免中文输入法回车误触发新对话
- 移除 Playground 功能及全部相关页面和组件
- 移除 Her 主题模式及相关样式代码

## [0.1.0] - 2026.03.06

### Changed

- 删除多余的无用组件
- 修正外部更新链接

### Fixed

- 默认 HTTP Client Read Buffer 调整为 4MB，替代原先的 64KB 默认值，避免图片过大的 Chunking Error
