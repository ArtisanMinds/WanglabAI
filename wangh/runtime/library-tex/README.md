# 图书馆 LaTeX 编译

本目录维护 WanglabAI 的编译镜像。编译与 PDF 定位均使用 CPU。[英文校对](../library-languagetool/)使用独立服务。

| 修改内容 | 生效位置 |
| --- | --- |
| 编译环境、中文字体、TeX Live 基础镜像 | [Dockerfile](Dockerfile) |
| 本地宏包与字体资源 | [texmf](texmf/) |
| latexmk、XeLaTeX 命令 | [run.py](run.py) |
| 编译并发、临时目录、容器限额与取消，SyncTeX 定位 | [broker.py](broker.py) |
| 模板清单与随项目导入的文件 | [tex_templates](../../../backend/open_webui/utils/library/tex_templates/) |
| 项目校验、编译接口 | [library_tex_tools.py](../../../backend/open_webui/routers/library_tex_tools.py) |
| 编辑器、协作、公式即时预览 | [写作编辑器](../../../src/lib/components/library/LibraryWriting.svelte) 和 [overleaf](../../../src/lib/components/library/overleaf/) |

从仓库根目录构建。`0.10.2` 的编译镜像使用 Dockerfile 固定的 LCPU `sharelatex-base:2025.1` Linux amd64 镜像。编译入口为 `latexmk`，按项目选择 `pdfLaTeX`、`XeLaTeX` 或 `LuaLaTeX`，由 `SyncTeX` 在源码和 PDF 之间定位。镜像安装 Noto CJK 字体并保留本地期刊模板依赖。

```sh
docker buildx build --load -t wanglabai-library-tex:0.10.2-tl2025.1 ./wangh/runtime/library-tex
python3 wangh/runtime/library-tex/check_templates.py wanglabai-library-tex:0.10.2-tl2025.1
```

发布时为验收后的镜像指定独立版本，在 [生产 Compose](../../deploy/production/compose.json) 的 `LIBRARY_TEX_IMAGE` 中选择它。编译和 PDF 定位通过 Unix socket 调用。编译容器只读挂载 SATA 暂存目录中的源码，内存上限 16 GiB，`/tmp` 使用上限 4 GiB 的 tmpfs。latexmk 在 tmpfs 中执行各轮排版，最终 PDF 与 SyncTeX 映射各写入暂存目录一次。BibTeX 从源码根目录读取相对路径引用。

PDF 定位不新建容器。服务启动时用同一镜像和同样的限额创建一个常驻定位容器，只读挂载暂存目录的 `previews`。每次定位在该容器内执行一次 `synctex view` 或 `synctex edit`，读取该修订保留的映射，单次限时 8 秒，不占编译并发。broker.py 随 WebUI 镜像发布，定位改动无需重建编译镜像。

生成有效 PDF 后，服务按项目、入口文件和编译器镜像保存辅助文件。包含可恢复错误的有效预览也更新缓存。未生成有效 PDF 的编译保留上次可用的辅助状态。下次编译时 latexmk 根据源文件变化决定重跑哪些步骤。单个缓存上限 64 MiB，保存在暂存目录的 `aux-cache`，合计超过 2 GiB 或 7 天未使用时按最近使用时间清理。诊断取最后一遍 TeX 和各参考文献最近一次 BibTeX 的输出。编译输出记录到 `result.log`，超过 2 MiB 时保留首尾并标记省略。线上核对需经过登录用户的写作 API，验证 PDF 和双向定位。
