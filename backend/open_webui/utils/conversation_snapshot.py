"""Read-only presentation of the native session history returned by DSH."""

from urllib.parse import quote


def native_conversation_messages(
    chat_id: str,
    entries: list[dict],
    *,
    attachment_base_url: str | None = None,
    include_file_references: bool = False,
) -> list[dict]:
    attachment_base_url = (
        attachment_base_url
        or f"/api/v1/chats/admin/{quote(chat_id, safe='')}/attachments"
    )
    messages = []
    steps = {}
    original_responses = {}
    deliveries = {}
    completed_steps = {
        (entry["event"]["data"].get("turn"), entry["event"]["data"].get("step"))
        for entry in entries
        if entry["event"]["type"] == "assistant/message"
        and entry["event"].get("surfaceOp", "append") == "append"
    }

    def assistant(event):
        data = event["data"]
        key = (data.get("turn"), data.get("step"))
        if key not in steps:
            item = {
                "id": f"step-{key[0]}-{key[1]}",
                "role": "assistant",
                "content": "",
                "timestamp": event["time"] / 1000,
                "done": False,
                "tools": [],
            }
            steps[key] = (item, {})
            messages.append(item)
        return steps[key]

    def content(blocks):
        text, reasoning, files = [], [], []
        for block in blocks:
            kind = block.get("type")
            if kind == "text":
                text.append(block.get("text", ""))
            elif kind == "reasoning":
                reasoning.append(block.get("text", ""))
            elif kind == "image":
                image = block["attachment"]
                file = {
                    "type": "image",
                    "name": image.get("name", ""),
                    "url": f"{attachment_base_url}/{quote(image['attachmentId'], safe='')}",
                }
                if include_file_references:
                    file.update(
                        native_image_ref=image,
                        size=image.get("bytes"),
                        meta={"content_type": image.get("mediaType")},
                    )
                files.append(file)
            elif kind == "file" and include_file_references:
                from open_webui.utils.dsh_file_attachments import native_file_reference

                if (ref := native_file_reference(block.get("attachment"))) is not None:
                    files.append(
                        {
                            "type": "workspace_file",
                            "name": ref["name"],
                            "size": ref["bytes"],
                            "native_file_ref": ref,
                        }
                    )
            elif kind == "tool-result":
                nested = content(block.get("content", []))
                text.append(nested["content"])
                files.extend(nested["files"])
        return {
            "content": "\n\n".join(text),
            "reasoning": "\n\n".join(reasoning),
            "files": files,
        }

    for entry in entries:
        event = entry["event"]
        kind, data = event["type"], event["data"]
        if kind == "user/message":
            # Injected system context is not a human conversation message.
            if data.get("source", {}).get("kind") != "user":
                continue
            messages.append(
                {
                    "id": data["id"],
                    "role": "user",
                    "done": True,
                    "timestamp": event["time"] / 1000,
                    **content(data["content"]),
                }
            )
        elif kind == "assistant/message":
            if event.get("surfaceOp", "append") != "append":
                continue
            item, _ = assistant(event)
            original_responses[event["seq"]] = item
            message = data["message"]
            item.update(
                {
                    "id": message["id"],
                    "model": message.get("source", {}).get("model", ""),
                    "done": True,
                    **content(message["content"]),
                }
            )
        elif kind == "assistant/text-edit":
            item = original_responses.get(data.get("messageSeq"))
            if item is not None:
                item.update(content(data["message"]["content"]))
        elif kind == "assistant/chunk":
            item, blocks = assistant(event)
            if (data.get("turn"), data.get("step")) in completed_steps:
                continue
            chunk = data["chunk"]
            index = chunk.get("index", 0)
            if chunk["type"] in {"text-delta", "reasoning-delta"}:
                block_type = "text" if chunk["type"] == "text-delta" else "reasoning"
                block = blocks.setdefault(index, {"type": block_type, "parts": []})
                block["parts"].append(chunk["text"])
            elif chunk["type"] == "block-end":
                blocks[index] = chunk["block"]
        elif kind == "llm/retry":
            item, blocks = assistant(event)
            blocks.clear()
            item.update(content([]))
        elif kind == "tool/call":
            item, _ = assistant(event)
            item["tools"].append(
                {
                    "id": data["callId"],
                    "name": data["name"],
                    "arguments": data["arguments"],
                    "status": "running",
                    "content": "",
                }
            )
        elif kind == "tool/result":
            if event.get("surfaceOp", "append") != "append":
                continue
            item, _ = assistant(event)
            message = data["message"]
            call_id = message.get("source", {}).get("callId")
            tool = next((tool for tool in item["tools"] if tool["id"] == call_id), None)
            if tool is None:
                tool = {
                    "id": call_id or str(event["seq"]),
                    "name": "Tool",
                    "arguments": "",
                }
                item["tools"].append(tool)
            result = content(message["content"])
            failed = bool(data.get("error")) or message.get("isError") is True or any(
                block.get("isError") for block in message["content"]
            )
            tool.update({**result, "status": "error" if failed else "completed"})
        elif kind == "deliverables/presented" and include_file_references:
            turn, call_id, files = (data.get(key) for key in ("turn", "callId", "files"))
            if type(turn) is not int or turn < 1 or not isinstance(call_id, str) or not call_id or not isinstance(files, list):
                continue
            for file in files:
                path = file.get("path") if isinstance(file, dict) else None
                if isinstance(path, str) and path.strip():
                    deliveries.setdefault(turn, {})[path] = {"type": "workspace_file", "path": path}
        elif kind == "turn/end":
            reason = data.get("reason", {})
            turn_steps = [
                item
                for (turn, _), (item, _) in steps.items()
                if turn == data.get("turn")
            ]
            for item in turn_steps:
                item["done"] = True
            if reason.get("kind") == "error":
                if not turn_steps:
                    item, _ = assistant(event)
                    item["done"] = True
                else:
                    item = turn_steps[-1]
                item["error"] = {
                    "content": str(
                        reason.get("error", {}).get("message") or "Response failed"
                    )
                }

    # Materialize an unfinished response once, after collecting its deltas.
    for key, (item, blocks) in steps.items():
        if key not in completed_steps:
            item.update(
                content(
                    [
                        (
                            {"type": block["type"], "text": "".join(block["parts"])}
                            if "parts" in block
                            else block
                        )
                        for _, block in sorted(blocks.items())
                    ]
                )
            )

    if deliveries:
        closing = {}
        for (turn, _), (item, _) in steps.items():
            closing[turn] = item
        for turn, files in deliveries.items():
            if turn in closing:
                closing[turn].setdefault("files", []).extend(files.values())

    return [
        item
        for item in messages
        if item.get("content")
        or item.get("reasoning")
        or item.get("files")
        or item.get("tools")
        or item.get("error")
    ]
