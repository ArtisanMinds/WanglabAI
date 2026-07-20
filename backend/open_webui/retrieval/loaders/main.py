import logging
import os

import ftfy
from langchain_community.document_loaders import TextLoader
from langchain_core.documents import Document

from open_webui.retrieval.loaders.mineru import MinerULoader


log = logging.getLogger(__name__)

MINERU_EXTENSIONS = {
    "pdf",
    "docx",
    "pptx",
    "xlsx",
    "png",
    "jpeg",
    "jpg",
    "jp2",
    "webp",
    "gif",
    "bmp",
    "tiff",
}

LOCAL_TEXT_EXTENSIONS = {
    "txt",
    "csv",
    "tsv",
    "md",
    "markdown",
    "rst",
    "htm",
    "html",
    "xml",
    "json",
    "jsonl",
    "yaml",
    "yml",
    "toml",
    "go",
    "py",
    "java",
    "sh",
    "bash",
    "bat",
    "ps1",
    "cmd",
    "js",
    "jsx",
    "ts",
    "tsx",
    "css",
    "scss",
    "cpp",
    "hpp",
    "h",
    "c",
    "cs",
    "sql",
    "log",
    "ini",
    "pl",
    "pm",
    "r",
    "dart",
    "dockerfile",
    "env",
    "php",
    "hs",
    "hsc",
    "lua",
    "nginxconf",
    "conf",
    "m",
    "mm",
    "plsql",
    "perl",
    "rb",
    "rs",
    "db2",
    "scala",
    "swift",
    "vue",
    "svelte",
    "ex",
    "exs",
    "erl",
    "lhs",
}


class Loader:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def load(
        self, filename: str, file_content_type: str, file_path: str
    ) -> list[Document]:
        loader = self._get_loader(filename, file_content_type, file_path)
        return [
            Document(
                page_content=ftfy.fix_text(doc.page_content), metadata=doc.metadata
            )
            for doc in loader.load()
        ]

    def _get_loader(self, filename: str, file_content_type: str, file_path: str):
        file_ext = os.path.splitext(filename)[1].lower().lstrip(".")
        if file_ext in MINERU_EXTENSIONS:
            timeout = int(self.kwargs.get("MINERU_API_TIMEOUT") or 600)
            return MinerULoader(
                file_path=file_path,
                api_url=self.kwargs.get("MINERU_API_URL", "http://localhost:8000"),
                params=self.kwargs.get("MINERU_PARAMS", {}),
                timeout=timeout,
                progress_callback=self.kwargs.get("progress_callback"),
            )

        is_text_mime = bool(file_content_type and file_content_type.startswith("text/"))
        if file_ext in LOCAL_TEXT_EXTENSIONS or is_text_mime:
            return TextLoader(file_path, autodetect_encoding=True)

        raise ValueError(f"Unsupported file type: {file_ext or file_content_type}")


__all__ = ["Loader", "MINERU_EXTENSIONS", "LOCAL_TEXT_EXTENSIONS"]
