# 图书馆英文校对

本目录维护校对服务、LaTeX 正文提取和原文位置映射。`0.10.2` 镜像从 Maven Central 安装 LanguageTool 6.8 HTTP 服务及英文规则，并以 `en-US` 校对。`yalafi/` 来源于 PyPI 的 YaLafi 1.5.0，源码和许可证与官方 wheel 一致。

```sh
docker buildx build --load -t wanglabai-library-languagetool:0.10.2-lt6.8 ./wangh/runtime/library-languagetool
```

[生产 Compose](../../deploy/production/compose.json) 为 `library-languagetool` 指定校对镜像。Java 服务监听容器内端口 8081，Python 服务通过端口 8080 提供 `/health` 和 `/lint`。校对容器限 4 CPU、3 GiB 内存，Java 堆上限 1536 MiB。每次 LaTeX 正文提取限 512 MiB 和 35 秒。
