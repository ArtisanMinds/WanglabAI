import os
import time
import requests
import logging
from typing import Callable, List, Optional
from langchain_core.documents import Document
from fastapi import HTTPException, status

log = logging.getLogger(__name__)


class MinerULoader:
    """Load documents through a locally hosted MinerU API."""

    def __init__(
        self,
        file_path: str,
        api_url: str = "http://localhost:8000",
        params: dict = None,
        timeout: Optional[int] = 600,
        progress_callback: Optional[Callable[[dict], None]] = None,
    ):
        self.file_path = file_path
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.progress_callback = progress_callback

        # Parse params dict with defaults
        self.params = dict(params or {})
        self.page_ranges = self.params.pop("page_ranges", "")

    def load(self) -> List[Document]:
        """Load and parse a document with the local MinerU API."""
        try:
            return self._load_local_api()
        except Exception as e:
            log.error(f"Error loading document with MinerU: {e}")
            raise

    def _load_local_api(self) -> List[Document]:
        """
        Load document using Local API.
        Uses MinerU's async task endpoints so OpenWebUI can surface queue and
        page-processing progress while the request is running.
        """
        log.info(f"Using MinerU Local API at {self.api_url}")

        filename = os.path.basename(self.file_path)

        # Build form data for Local API
        form_data = self._encode_form_data({
            **self.params,
            "return_md": "true",
        })

        # Page ranges (Local API uses start_page_id and end_page_id)
        if self.page_ranges:
            # For simplicity, if page_ranges is specified, log a warning
            # Full page range parsing would require parsing the string
            log.warning(
                f"Page ranges '{self.page_ranges}' specified but Local API uses different format. "
                "Consider using start_page_id/end_page_id parameters if needed."
            )

        result = self._submit_and_wait_local_task(filename, form_data)

        # Extract markdown content from response
        if "results" not in result:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail="MinerU Local API response missing 'results' field",
            )

        results = result["results"]
        if not results:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="MinerU returned empty results",
            )

        # Get the first (and typically only) result
        file_result = list(results.values())[0]
        markdown_content = file_result.get("md_content", "")

        if not markdown_content:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="MinerU returned empty markdown content",
            )

        log.info(f"Successfully parsed document with MinerU Local API: {filename}")

        # Create metadata
        metadata = {
            "source": filename,
            "backend": result.get("backend", "unknown"),
            "version": result.get("version", "unknown"),
        }

        return [Document(page_content=markdown_content, metadata=metadata)]

    def _submit_and_wait_local_task(self, filename: str, form_data):
        task_id = None
        task_finished = False
        try:
            with open(self.file_path, "rb") as f:
                files = {"files": (filename, f, "application/octet-stream")}

                log.info(f"Submitting file to MinerU Local API: {filename}")
                log.debug(f"Local API parameters: {form_data}")

                response = requests.post(
                    f"{self.api_url}/tasks",
                    data=form_data,
                    files=files,
                    timeout=min(self.timeout or 600, 60),
                )

            if response.status_code in (404, 405):
                return self._load_local_api_sync(filename, form_data)

            response.raise_for_status()
            task = response.json()
            task_id = task.get("task_id")
            if not task_id:
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY,
                    detail="MinerU Local API task response missing task_id",
                )

            self._emit_progress(task)
            deadline = time.monotonic() + (self.timeout or 600)
            last_status = task

            while time.monotonic() < deadline:
                status_response = requests.get(
                    f"{self.api_url}/tasks/{task_id}",
                    timeout=15,
                )
                status_response.raise_for_status()
                last_status = status_response.json()
                self._emit_progress(last_status)

                task_status = last_status.get("status")
                if task_status == "completed":
                    result_response = requests.get(
                        f"{self.api_url}/tasks/{task_id}/result",
                        timeout=self.timeout,
                    )
                    result_response.raise_for_status()
                    result = result_response.json()
                    task_finished = True
                    return result

                if task_status == "failed":
                    task_finished = True
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST,
                        detail=f"MinerU Local API task failed: {last_status.get('error')}",
                    )

                time.sleep(1)

            raise HTTPException(
                status.HTTP_504_GATEWAY_TIMEOUT,
                detail=f"MinerU Local API task timed out: {last_status}",
            )

        except FileNotFoundError:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, detail=f"File not found: {self.file_path}"
            )
        except requests.Timeout:
            raise HTTPException(
                status.HTTP_504_GATEWAY_TIMEOUT,
                detail="MinerU Local API request timed out",
            )
        except requests.HTTPError as e:
            error_detail = f"MinerU Local API request failed: {e}"
            if e.response is not None:
                try:
                    error_data = e.response.json()
                    error_detail += f" - {error_data}"
                except Exception:
                    error_detail += f" - {e.response.text}"
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=error_detail)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Error calling MinerU Local API: {str(e)}",
            )
        finally:
            if task_id and not task_finished:
                self._cancel_local_task(task_id)

    def _cancel_local_task(self, task_id: str):
        try:
            response = requests.delete(
                f"{self.api_url}/tasks/{task_id}",
                params={"cleanup": "true"},
                timeout=15,
            )
            if response.status_code in (404, 405):
                log.info(
                    "MinerU Local API task cancel is unavailable or task is gone: %s",
                    task_id,
                )
                return
            if response.status_code == 409:
                log.info(
                    "MinerU Local API task is already processing; pending cancel skipped: %s",
                    task_id,
                )
                return
            response.raise_for_status()
            log.info(
                "Canceled MinerU Local API task after OpenWebUI stopped waiting: %s",
                task_id,
            )
        except requests.RequestException as exc:
            log.warning("Failed to cancel MinerU Local API task %s: %s", task_id, exc)

    def _load_local_api_sync(self, filename: str, form_data):
        with open(self.file_path, "rb") as f:
            files = {"files": (filename, f, "application/octet-stream")}
            response = requests.post(
                f"{self.api_url}/file_parse",
                data=form_data,
                files=files,
                timeout=self.timeout,
            )
            response.raise_for_status()

        try:
            return response.json()
        except ValueError as e:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail=f"Invalid JSON response from MinerU Local API: {e}",
            )

    def _emit_progress(self, task_status: dict):
        if self.progress_callback is None:
            return

        progress = task_status.get("progress") or {}
        mineru_status = task_status.get("status")
        phase = progress.get("phase")
        if mineru_status == "pending":
            phase = "waiting"
        elif mineru_status == "completed":
            phase = "completed"
        elif mineru_status == "failed":
            phase = "failed"
        elif not phase:
            phase = "processing"

        self.progress_callback(
            {
                "phase": phase,
                "progress": progress.get("percent", 0),
                "completed_pages": progress.get("completed_pages", 0),
                "total_pages": progress.get("total_pages", 0),
                "queued_ahead": task_status.get("queued_ahead"),
                "mineru_task_id": task_status.get("task_id"),
                "mineru_status": mineru_status,
            }
        )

    def _encode_form_data(self, data: dict) -> list[tuple[str, str]]:
        form_data = []

        for key, value in data.items():
            if value is None:
                continue

            values = value if isinstance(value, (list, tuple)) else [value]
            for item in values:
                if isinstance(item, bool):
                    item = "true" if item else "false"
                form_data.append((key, str(item)))

        return form_data
