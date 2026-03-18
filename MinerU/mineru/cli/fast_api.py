import sys
import uuid
import os
import re
import tempfile
import asyncio
import uvicorn
import click
import zipfile
import shutil
import json
from datetime import datetime, timezone
from pathlib import Path
import glob
from fastapi import Depends, FastAPI, HTTPException, UploadFile, File, Form, BackgroundTasks
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, FileResponse
from typing import Any, Dict, List, Optional
from loguru import logger

log_level = os.getenv("MINERU_LOG_LEVEL", "INFO").upper()
logger.remove()  # 移除默认handler
logger.add(sys.stderr, level=log_level)  # 添加新handler

from base64 import b64encode

from mineru.cli.common import aio_do_parse, read_fn, pdf_suffixes, image_suffixes
from mineru.utils.cli_parser import arg_parse
from mineru.utils.guess_suffix_or_lang import guess_suffix_by_path
from mineru.version import __version__
from mineru.backend.vlm.vlm_analyze import ModelSingleton as VlmModelSingleton

# 并发控制器
_request_semaphore: Optional[asyncio.Semaphore] = None
_task_store_lock = asyncio.Lock()
_task_store: Dict[str, Dict[str, Any]] = {}
TASKS_ROOT_ENV = "MINERU_API_TASKS_ROOT"


# 并发控制依赖函数
async def limit_concurrency():
    if _request_semaphore is not None:
        # 检查信号量是否已用尽，如果是则拒绝请求
        if _request_semaphore._value == 0:
            raise HTTPException(
                status_code=503,
                detail=f"Server is at maximum capacity: {os.getenv('MINERU_API_MAX_CONCURRENT_REQUESTS', 'unset')}. Please try again later.",
            )
        async with _request_semaphore:
            yield
    else:
        yield


def create_app():
    # By default, the OpenAPI documentation endpoints (openapi_url, docs_url, redoc_url) are enabled.
    # To disable the FastAPI docs and schema endpoints, set the environment variable MINERU_API_ENABLE_FASTAPI_DOCS=0.
    enable_docs = str(os.getenv("MINERU_API_ENABLE_FASTAPI_DOCS", "1")).lower() in (
        "1",
        "true",
        "yes",
    )
    app = FastAPI(
        openapi_url="/openapi.json" if enable_docs else None,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
    )

    # 初始化并发控制器：从环境变量MINERU_API_MAX_CONCURRENT_REQUESTS读取
    global _request_semaphore
    try:
        max_concurrent_requests = int(
            os.getenv("MINERU_API_MAX_CONCURRENT_REQUESTS", "0")
        )
    except ValueError:
        max_concurrent_requests = 0

    if max_concurrent_requests > 0:
        _request_semaphore = asyncio.Semaphore(max_concurrent_requests)
        logger.info(f"Request concurrency limited to {max_concurrent_requests}")

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    return app


app = create_app()


def sanitize_filename(filename: str) -> str:
    """
    格式化压缩文件的文件名
    移除路径遍历字符, 保留 Unicode 字母、数字、._-
    禁止隐藏文件
    """
    sanitized = re.sub(r"[/\\.]{2,}|[/\\]", "", filename)
    sanitized = re.sub(r"[^\w.-]", "_", sanitized, flags=re.UNICODE)
    if sanitized.startswith("."):
        sanitized = "_" + sanitized[1:]
    return sanitized or "unnamed"


def cleanup_file(file_path: str) -> None:
    """清理临时文件或目录"""
    try:
        if os.path.exists(file_path):
            if os.path.isfile(file_path):
                os.remove(file_path)
            elif os.path.isdir(file_path):
                shutil.rmtree(file_path)
    except Exception as e:
        logger.warning(f"fail clean file {file_path}: {e}")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_tasks_root() -> str:
    return os.path.abspath(os.getenv(TASKS_ROOT_ENV, "./output/tasks"))


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def write_json_file(path: str, data: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def read_json_file(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def sanitize_relative_path(path: str) -> str:
    normalized = path.replace("\\", "/").strip("/")
    if not normalized:
        raise HTTPException(status_code=400, detail="Invalid path")
    parts = [part for part in normalized.split("/") if part not in ("", ".", "..")]
    if not parts:
        raise HTTPException(status_code=400, detail="Invalid path")
    return "/".join(parts)


def get_task_paths(task_id: str) -> Dict[str, str]:
    task_root = os.path.join(get_tasks_root(), task_id)
    return {
        "root": task_root,
        "input": os.path.join(task_root, "input"),
        "result": os.path.join(task_root, "result"),
        "meta": os.path.join(task_root, "meta"),
        "status": os.path.join(task_root, "meta", "status.json"),
        "response": os.path.join(task_root, "meta", "response.json"),
        "zip": os.path.join(task_root, "meta", "results.zip"),
    }


def list_task_states(limit: int = 200) -> List[Dict[str, Any]]:
    tasks_root = get_tasks_root()
    if not os.path.exists(tasks_root):
        return []

    task_states: List[Dict[str, Any]] = []
    for task_id in os.listdir(tasks_root):
        status_path = get_task_paths(task_id)["status"]
        if not os.path.exists(status_path):
            continue
        try:
            task_states.append(read_json_file(status_path))
        except Exception as error:
            logger.warning(f"failed to read task state {status_path}: {error}")

    task_states.sort(
        key=lambda item: item.get("updated_at") or item.get("created_at") or "",
        reverse=True,
    )
    return task_states[:limit]


def get_parse_dir(base_result_dir: str, pdf_name: str, backend: str, parse_method: str) -> Optional[str]:
    if backend.startswith("pipeline"):
        return os.path.join(base_result_dir, pdf_name, parse_method)
    if backend.startswith("vlm"):
        return os.path.join(base_result_dir, pdf_name, "vlm")
    if backend.startswith("hybrid"):
        return os.path.join(base_result_dir, pdf_name, f"hybrid_{parse_method}")
    return None


def collect_task_files(task_result_dir: str) -> List[Dict[str, Any]]:
    files: List[Dict[str, Any]] = []
    if not os.path.exists(task_result_dir):
        return files

    for root, _, names in os.walk(task_result_dir):
        for name in sorted(names):
            abs_path = os.path.join(root, name)
            rel_path = os.path.relpath(abs_path, task_result_dir).replace("\\", "/")
            files.append({"path": rel_path, "size": os.path.getsize(abs_path)})
    return files


def encode_image(image_path: str) -> str:
    """Encode image using base64"""
    with open(image_path, "rb") as f:
        return b64encode(f.read()).decode()


def get_infer_result(
    file_suffix_identifier: str, pdf_name: str, parse_dir: str
) -> Optional[str]:
    """从结果文件中读取推理结果"""
    result_file_path = os.path.join(parse_dir, f"{pdf_name}{file_suffix_identifier}")
    if os.path.exists(result_file_path):
        with open(result_file_path, "r", encoding="utf-8") as fp:
            return fp.read()
    return None


def build_response_payload(
    base_result_dir: str,
    pdf_file_names: List[str],
    backend: str,
    parse_method: str,
    return_md: bool,
    return_middle_json: bool,
    return_model_output: bool,
    return_content_list: bool,
    return_images: bool,
) -> Dict[str, Any]:
    result_dict: Dict[str, Dict[str, Any]] = {}

    for pdf_name in pdf_file_names:
        result_dict[pdf_name] = {}
        data = result_dict[pdf_name]
        parse_dir = get_parse_dir(base_result_dir, pdf_name, backend, parse_method)

        if not parse_dir or not os.path.exists(parse_dir):
            continue

        if return_md:
            data["md_content"] = get_infer_result(".md", pdf_name, parse_dir)
        if return_middle_json:
            data["middle_json"] = get_infer_result("_middle.json", pdf_name, parse_dir)
        if return_model_output:
            data["model_output"] = get_infer_result("_model.json", pdf_name, parse_dir)
        if return_content_list:
            data["content_list"] = get_infer_result("_content_list.json", pdf_name, parse_dir)
            content_list_v2 = get_infer_result("_content_list_v2.json", pdf_name, parse_dir)
            if content_list_v2 is not None:
                data["content_list_v2"] = content_list_v2
        if return_images:
            images_dir = os.path.join(parse_dir, "images")
            safe_pattern = os.path.join(glob.escape(images_dir), "*.jpg")
            image_paths = glob.glob(safe_pattern)
            data["images"] = {
                os.path.basename(image_path): f"data:image/jpeg;base64,{encode_image(image_path)}"
                for image_path in image_paths
            }

    return {
        "backend": backend,
        "version": __version__,
        "results": result_dict,
    }


def write_results_zip(zip_path: str, task_result_dir: str, files_manifest: List[Dict[str, Any]]) -> str:
    ensure_dir(os.path.dirname(zip_path))
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in files_manifest:
            abs_path = os.path.join(task_result_dir, item["path"])
            if os.path.exists(abs_path):
                zf.write(abs_path, arcname=item["path"])
    return zip_path


async def persist_task_state(task_state: Dict[str, Any]) -> None:
    paths = get_task_paths(task_state["task_id"])
    ensure_dir(paths["meta"])
    write_json_file(paths["status"], task_state)
    async with _task_store_lock:
        _task_store[task_state["task_id"]] = task_state


async def update_task_state(task_id: str, **updates: Any) -> Dict[str, Any]:
    async with _task_store_lock:
        task_state = dict(_task_store[task_id])
        task_state.update(updates)
        task_state["updated_at"] = utc_now_iso()
        _task_store[task_id] = task_state
    await persist_task_state(task_state)
    return task_state


async def load_task_state(task_id: str) -> Dict[str, Any]:
    async with _task_store_lock:
        task_state = _task_store.get(task_id)
    if task_state is not None:
        return task_state

    status_path = get_task_paths(task_id)["status"]
    if not os.path.exists(status_path):
        raise HTTPException(status_code=404, detail=f"Task not found: {task_id}")

    task_state = read_json_file(status_path)
    async with _task_store_lock:
        _task_store[task_id] = task_state
    return task_state


def create_task_state(
    task_id: str,
    paths: Dict[str, str],
    task_name: Optional[str],
    backend: str,
    parse_method: str,
    file_names: List[str],
    request_options: Dict[str, Any],
) -> Dict[str, Any]:
    file_items = [
        {
            "name": file_name,
            "index": index,
            "status": "queued",
            "stage": "queued",
            "error": None,
        }
        for index, file_name in enumerate(file_names)
    ]
    return {
        "task_id": task_id,
        "task_name": task_name or f"Task {task_id[:8]}",
        "status": "queued",
        "stage": "queued",
        "message": "Task accepted",
        "backend": backend,
        "parse_method": parse_method,
        "file_names": file_names,
        "request_options": request_options,
        "task_root": paths["root"],
        "input_dir": paths["input"],
        "result_dir": paths["result"],
        "status_file": paths["status"],
        "response_file": paths["response"],
        "zip_file": paths["zip"],
        "files": [],
        "file_items": file_items,
        "progress": {
            "total_files": len(file_names),
            "completed_files": 0,
            "failed_files": 0,
            "current_file": None,
            "current_index": None,
            "percent": 0,
        },
        "error": None,
        "created_at": utc_now_iso(),
        "updated_at": utc_now_iso(),
        "started_at": None,
        "completed_at": None,
    }


async def run_parse_task(
    task_id: str,
    pdf_file_names: List[str],
    pdf_bytes_list: List[bytes],
    actual_lang_list: List[str],
    backend: str,
    parse_method: str,
    formula_enable: bool,
    table_enable: bool,
    server_url: Optional[str],
    return_md: bool,
    return_middle_json: bool,
    return_model_output: bool,
    return_content_list: bool,
    return_images: bool,
    start_page_id: int,
    end_page_id: int,
    config: Dict[str, Any],
) -> None:
    task_state = await load_task_state(task_id)
    result_dir = task_state["result_dir"]
    response_path = task_state["response_file"]
    zip_path = task_state["zip_file"]
    dump_orig_pdf = return_middle_json or return_model_output or return_content_list
    file_items = list(task_state["file_items"])
    total_files = len(file_items)
    completed_files = 0
    failed_files = 0

    await update_task_state(
        task_id,
        status="running",
        stage="parsing",
        message="Parsing started",
        started_at=utc_now_iso(),
        progress={
            "total_files": total_files,
            "completed_files": 0,
            "failed_files": 0,
            "current_file": file_items[0]["name"] if file_items else None,
            "current_index": 0 if file_items else None,
            "percent": 0,
        },
    )

    try:
        for index, (pdf_name, pdf_bytes, lang) in enumerate(zip(pdf_file_names, pdf_bytes_list, actual_lang_list)):
            file_items[index]["status"] = "running"
            file_items[index]["stage"] = "parsing"
            await update_task_state(
                task_id,
                stage="parsing",
                message=f"Parsing {pdf_name}",
                file_items=file_items,
                progress={
                    "total_files": total_files,
                    "completed_files": completed_files,
                    "failed_files": failed_files,
                    "current_file": pdf_name,
                    "current_index": index,
                    "percent": int(((completed_files + failed_files) / total_files) * 100) if total_files else 0,
                },
            )

            def _run_single_parse() -> None:
                if backend.startswith("hybrid") or backend.startswith("vlm"):
                    # Avoid reusing a dead/stale AsyncLLM across PDFs. This keeps each
                    # PDF on a fresh VLM predictor instance at the cost of extra startup time.
                    VlmModelSingleton().clear_all()
                asyncio.run(
                    aio_do_parse(
                        output_dir=result_dir,
                        pdf_file_names=[pdf_name],
                        pdf_bytes_list=[pdf_bytes],
                        p_lang_list=[lang],
                        backend=backend,
                        parse_method=parse_method,
                        formula_enable=formula_enable,
                        table_enable=table_enable,
                        server_url=server_url,
                        f_draw_layout_bbox=False,
                        f_draw_span_bbox=False,
                        f_dump_md=return_md,
                        f_dump_middle_json=return_middle_json,
                        f_dump_model_output=return_model_output,
                        f_dump_orig_pdf=dump_orig_pdf,
                        f_dump_content_list=return_content_list,
                        start_page_id=start_page_id,
                        end_page_id=end_page_id,
                        **config,
                    )
                )
            try:
                await asyncio.to_thread(_run_single_parse)
                completed_files += 1
                file_items[index]["status"] = "done"
                file_items[index]["stage"] = "done"
            except Exception as file_error:
                logger.exception(file_error)
                failed_files += 1
                file_items[index]["status"] = "error"
                file_items[index]["stage"] = "error"
                file_items[index]["error"] = str(file_error)
                await update_task_state(
                    task_id,
                    message=f"Failed on {pdf_name}",
                    file_items=file_items,
                    progress={
                        "total_files": total_files,
                        "completed_files": completed_files,
                        "failed_files": failed_files,
                        "current_file": pdf_name,
                        "current_index": index,
                        "percent": int(((completed_files + failed_files) / total_files) * 100) if total_files else 0,
                    },
                )
                continue

            await update_task_state(
                task_id,
                message=f"Finished {pdf_name}",
                file_items=file_items,
                progress={
                    "total_files": total_files,
                    "completed_files": completed_files,
                    "failed_files": failed_files,
                    "current_file": pdf_name,
                    "current_index": index,
                    "percent": int(((completed_files + failed_files) / total_files) * 100) if total_files else 0,
                },
            )

        await update_task_state(task_id, stage="finalizing", message="Collecting result files")

        response_payload = build_response_payload(
            result_dir,
            pdf_file_names,
            backend,
            parse_method,
            return_md,
            return_middle_json,
            return_model_output,
            return_content_list,
            return_images,
        )
        files_manifest = collect_task_files(result_dir)
        write_json_file(response_path, response_payload)
        write_results_zip(zip_path, result_dir, files_manifest)

        final_status = "done"
        final_message = "Task completed"
        if failed_files and completed_files:
            final_status = "partial_success"
            final_message = "Task completed with some failed files"
        elif failed_files and not completed_files:
            final_status = "error"
            final_message = "All files failed"

        await update_task_state(
            task_id,
            status=final_status,
            stage="done" if final_status != "error" else "error",
            message=final_message,
            files=files_manifest,
            file_items=file_items,
            progress={
                "total_files": total_files,
                "completed_files": completed_files,
                "failed_files": failed_files,
                "current_file": None,
                "current_index": None,
                "percent": 100 if total_files else 0,
            },
            completed_at=utc_now_iso(),
        )
    except Exception as e:
        logger.exception(e)
        await update_task_state(
            task_id,
            status="error",
            stage="error",
            message="Task failed",
            error=str(e),
            completed_at=utc_now_iso(),
        )


@app.post(path="/file_parse", dependencies=[Depends(limit_concurrency)])
async def parse_pdf(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(
        ..., description="Upload pdf or image files for parsing"
    ),
    output_dir: str = Form("./output", description="Output local directory"),
    lang_list: List[str] = Form(
        ["ch"],
        description="""(Adapted only for pipeline and hybrid backend)Input the languages in the pdf to improve OCR accuracy.Options:
- ch: Chinese, English, Chinese Traditional.
- ch_lite: Chinese, English, Chinese Traditional, Japanese.
- ch_server: Chinese, English, Chinese Traditional, Japanese.
- en: English.
- korean: Korean, English.
- japan: Chinese, English, Chinese Traditional, Japanese.
- chinese_cht: Chinese, English, Chinese Traditional, Japanese.
- ta: Tamil, English.
- te: Telugu, English.
- ka: Kannada.
- th: Thai, English.
- el: Greek, English.
- latin: French, German, Afrikaans, Italian, Spanish, Bosnian, Portuguese, Czech, Welsh, Danish, Estonian, Irish, Croatian, Uzbek, Hungarian, Serbian (Latin), Indonesian, Occitan, Icelandic, Lithuanian, Maori, Malay, Dutch, Norwegian, Polish, Slovak, Slovenian, Albanian, Swedish, Swahili, Tagalog, Turkish, Latin, Azerbaijani, Kurdish, Latvian, Maltese, Pali, Romanian, Vietnamese, Finnish, Basque, Galician, Luxembourgish, Romansh, Catalan, Quechua.
- arabic: Arabic, Persian, Uyghur, Urdu, Pashto, Kurdish, Sindhi, Balochi, English.
- east_slavic: Russian, Belarusian, Ukrainian, English.
- cyrillic: Russian, Belarusian, Ukrainian, Serbian (Cyrillic), Bulgarian, Mongolian, Abkhazian, Adyghe, Kabardian, Avar, Dargin, Ingush, Chechen, Lak, Lezgin, Tabasaran, Kazakh, Kyrgyz, Tajik, Macedonian, Tatar, Chuvash, Bashkir, Malian, Moldovan, Udmurt, Komi, Ossetian, Buryat, Kalmyk, Tuvan, Sakha, Karakalpak, English.
- devanagari: Hindi, Marathi, Nepali, Bihari, Maithili, Angika, Bhojpuri, Magahi, Santali, Newari, Konkani, Sanskrit, Haryanvi, English.
""",
    ),
    backend: str = Form(
        "hybrid-auto-engine",
        description="""The backend for parsing:
- pipeline: More general, supports multiple languages, hallucination-free.
- vlm-auto-engine: High accuracy via local computing power, supports Chinese and English documents only.
- vlm-http-client: High accuracy via remote computing power(client suitable for openai-compatible servers), supports Chinese and English documents only.
- hybrid-auto-engine: Next-generation high accuracy solution via local computing power, supports multiple languages.
- hybrid-http-client: High accuracy via remote computing power but requires a little local computing power(client suitable for openai-compatible servers), supports multiple languages.""",
    ),
    parse_method: str = Form(
        "auto",
        description="""(Adapted only for pipeline and hybrid backend)The method for parsing PDF:
- auto: Automatically determine the method based on the file type
- txt: Use text extraction method
- ocr: Use OCR method for image-based PDFs
""",
    ),
    formula_enable: bool = Form(True, description="Enable formula parsing."),
    table_enable: bool = Form(True, description="Enable table parsing."),
    server_url: Optional[str] = Form(
        None,
        description="(Adapted only for <vlm/hybrid>-http-client backend)openai compatible server url, e.g., http://127.0.0.1:30000",
    ),
    return_md: bool = Form(True, description="Return markdown content in response"),
    return_middle_json: bool = Form(
        False, description="Return middle JSON in response"
    ),
    return_model_output: bool = Form(
        False, description="Return model output JSON in response"
    ),
    return_content_list: bool = Form(
        False, description="Return content list JSON in response"
    ),
    return_images: bool = Form(
        False, description="Return extracted images in response"
    ),
    response_format_zip: bool = Form(
        False, description="Return results as a ZIP file instead of JSON"
    ),
    start_page_id: int = Form(
        0, description="The starting page for PDF parsing, beginning from 0"
    ),
    end_page_id: int = Form(
        99999, description="The ending page for PDF parsing, beginning from 0"
    ),
):
    # 获取命令行配置参数
    config = getattr(app.state, "config", {})

    try:
        # 创建唯一的输出目录
        unique_dir = os.path.join(output_dir, str(uuid.uuid4()))
        os.makedirs(unique_dir, exist_ok=True)
        background_tasks.add_task(cleanup_file, unique_dir)

        # 处理上传的PDF文件
        pdf_file_names = []
        pdf_bytes_list = []

        for file in files:
            content = await file.read()
            file_path = Path(file.filename)

            # 创建临时文件
            temp_path = Path(unique_dir) / file_path.name
            with open(temp_path, "wb") as f:
                f.write(content)

            # 如果是图像文件或PDF，使用read_fn处理
            file_suffix = guess_suffix_by_path(temp_path)
            if file_suffix in pdf_suffixes + image_suffixes:
                try:
                    pdf_bytes = read_fn(temp_path)
                    pdf_bytes_list.append(pdf_bytes)
                    pdf_file_names.append(file_path.stem)
                    os.remove(temp_path)  # 删除临时文件
                except Exception as e:
                    return JSONResponse(
                        status_code=400,
                        content={"error": f"Failed to load file: {str(e)}"},
                    )
            else:
                return JSONResponse(
                    status_code=400,
                    content={"error": f"Unsupported file type: {file_suffix}"},
                )

        # 设置语言列表，确保与文件数量一致
        actual_lang_list = lang_list
        if len(actual_lang_list) != len(pdf_file_names):
            # 如果语言列表长度不匹配，使用第一个语言或默认"ch"
            actual_lang_list = [
                actual_lang_list[0] if actual_lang_list else "ch"
            ] * len(pdf_file_names)

        # 调用异步处理函数
        await aio_do_parse(
            output_dir=unique_dir,
            pdf_file_names=pdf_file_names,
            pdf_bytes_list=pdf_bytes_list,
            p_lang_list=actual_lang_list,
            backend=backend,
            parse_method=parse_method,
            formula_enable=formula_enable,
            table_enable=table_enable,
            server_url=server_url,
            f_draw_layout_bbox=False,
            f_draw_span_bbox=False,
            f_dump_md=return_md,
            f_dump_middle_json=return_middle_json,
            f_dump_model_output=return_model_output,
            f_dump_orig_pdf=False,
            f_dump_content_list=return_content_list,
            start_page_id=start_page_id,
            end_page_id=end_page_id,
            **config,
        )

        # 根据 response_format_zip 决定返回类型
        if response_format_zip:
            zip_fd, zip_path = tempfile.mkstemp(suffix=".zip", prefix="mineru_results_")
            os.close(zip_fd)
            background_tasks.add_task(cleanup_file, zip_path)

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for pdf_name in pdf_file_names:
                    safe_pdf_name = sanitize_filename(pdf_name)

                    if backend.startswith("pipeline"):
                        parse_dir = os.path.join(unique_dir, pdf_name, parse_method)
                    elif backend.startswith("vlm"):
                        parse_dir = os.path.join(unique_dir, pdf_name, "vlm")
                    elif backend.startswith("hybrid"):
                        parse_dir = os.path.join(
                            unique_dir, pdf_name, f"hybrid_{parse_method}"
                        )
                    else:
                        # 未知 backend，跳过此文件
                        logger.warning(f"Unknown backend type: {backend}, skipping {pdf_name}")
                        continue

                    if not os.path.exists(parse_dir):
                        continue

                    # 写入文本类结果
                    if return_md:
                        path = os.path.join(parse_dir, f"{pdf_name}.md")
                        if os.path.exists(path):
                            zf.write(
                                path,
                                arcname=os.path.join(
                                    safe_pdf_name, f"{safe_pdf_name}.md"
                                ),
                            )

                    if return_middle_json:
                        path = os.path.join(parse_dir, f"{pdf_name}_middle.json")
                        if os.path.exists(path):
                            zf.write(
                                path,
                                arcname=os.path.join(
                                    safe_pdf_name, f"{safe_pdf_name}_middle.json"
                                ),
                            )

                    if return_model_output:
                        path = os.path.join(parse_dir, f"{pdf_name}_model.json")
                        if os.path.exists(path):
                            zf.write(
                                path,
                                arcname=os.path.join(
                                    safe_pdf_name, f"{safe_pdf_name}_model.json"
                                ),
                            )

                    if return_content_list:
                        path = os.path.join(parse_dir, f"{pdf_name}_content_list.json")
                        if os.path.exists(path):
                            zf.write(
                                path,
                                arcname=os.path.join(
                                    safe_pdf_name, f"{safe_pdf_name}_content_list.json"
                                ),
                            )

                    # 写入图片
                    if return_images:
                        images_dir = os.path.join(parse_dir, "images")
                        image_paths = glob.glob(
                            os.path.join(glob.escape(images_dir), "*.jpg")
                        )
                        for image_path in image_paths:
                            zf.write(
                                image_path,
                                arcname=os.path.join(
                                    safe_pdf_name,
                                    "images",
                                    os.path.basename(image_path),
                                ),
                            )

            return FileResponse(
                path=zip_path,
                media_type="application/zip",
                filename="results.zip",
            )
        else:
            # 构建 JSON 结果
            result_dict = {}
            for pdf_name in pdf_file_names:
                result_dict[pdf_name] = {}
                data = result_dict[pdf_name]

                if backend.startswith("pipeline"):
                    parse_dir = os.path.join(unique_dir, pdf_name, parse_method)
                elif backend.startswith("vlm"):
                    parse_dir = os.path.join(unique_dir, pdf_name, "vlm")
                elif backend.startswith("hybrid"):
                    parse_dir = os.path.join(
                        unique_dir, pdf_name, f"hybrid_{parse_method}"
                    )
                else:
                    # 未知 backend，跳过此文件
                    logger.warning(f"Unknown backend type: {backend}, skipping {pdf_name}")
                    continue

                if os.path.exists(parse_dir):
                    if return_md:
                        data["md_content"] = get_infer_result(
                            ".md", pdf_name, parse_dir
                        )
                    if return_middle_json:
                        data["middle_json"] = get_infer_result(
                            "_middle.json", pdf_name, parse_dir
                        )
                    if return_model_output:
                        data["model_output"] = get_infer_result(
                            "_model.json", pdf_name, parse_dir
                        )
                    if return_content_list:
                        data["content_list"] = get_infer_result(
                            "_content_list.json", pdf_name, parse_dir
                        )
                    if return_images:
                        images_dir = os.path.join(parse_dir, "images")
                        safe_pattern = os.path.join(glob.escape(images_dir), "*.jpg")
                        image_paths = glob.glob(safe_pattern)
                        data["images"] = {
                            os.path.basename(
                                image_path
                            ): f"data:image/jpeg;base64,{encode_image(image_path)}"
                            for image_path in image_paths
                        }

            return JSONResponse(
                status_code=200,
                content={
                    "backend": backend,
                    "version": __version__,
                    "results": result_dict,
                },
            )
    except Exception as e:
        logger.exception(e)
        return JSONResponse(
            status_code=500, content={"error": f"Failed to process file: {str(e)}"}
        )


@app.post(path="/file_parse_async", dependencies=[Depends(limit_concurrency)])
async def parse_pdf_async(
    files: List[UploadFile] = File(..., description="Upload pdf or image files for parsing"),
    output_dir: str = Form("./output", description="Ignored for async mode"),
    task_name: Optional[str] = Form(None),
    lang_list: List[str] = Form(["ch"]),
    backend: str = Form("hybrid-auto-engine"),
    parse_method: str = Form("auto"),
    formula_enable: bool = Form(True),
    table_enable: bool = Form(True),
    server_url: Optional[str] = Form(None),
    return_md: bool = Form(True),
    return_middle_json: bool = Form(True),
    return_model_output: bool = Form(True),
    return_content_list: bool = Form(True),
    return_images: bool = Form(False),
    start_page_id: int = Form(0),
    end_page_id: int = Form(99999),
):
    del output_dir
    config = getattr(app.state, "config", {})
    task_id = uuid.uuid4().hex
    paths = get_task_paths(task_id)
    ensure_dir(paths["input"])
    ensure_dir(paths["result"])
    ensure_dir(paths["meta"])

    pdf_file_names: List[str] = []
    pdf_bytes_list: List[bytes] = []

    try:
        for file in files:
            content = await file.read()
            file_path = Path(file.filename)
            temp_path = Path(paths["input"]) / file_path.name
            with open(temp_path, "wb") as f:
                f.write(content)

            file_suffix = guess_suffix_by_path(temp_path)
            if file_suffix not in pdf_suffixes + image_suffixes:
                raise HTTPException(status_code=400, detail=f"Unsupported file type: {file_suffix}")

            pdf_bytes = read_fn(temp_path)
            pdf_bytes_list.append(pdf_bytes)
            pdf_file_names.append(file_path.stem)

        actual_lang_list = lang_list
        if len(actual_lang_list) != len(pdf_file_names):
            actual_lang_list = [actual_lang_list[0] if actual_lang_list else "ch"] * len(pdf_file_names)

        request_options = {
            "task_name": task_name,
            "backend": backend,
            "parse_method": parse_method,
            "formula_enable": formula_enable,
            "table_enable": table_enable,
            "server_url": server_url,
            "return_md": return_md,
            "return_middle_json": return_middle_json,
            "return_model_output": return_model_output,
            "return_content_list": return_content_list,
            "return_images": return_images,
            "start_page_id": start_page_id,
            "end_page_id": end_page_id,
            "lang_list": actual_lang_list,
        }

        task_state = create_task_state(
            task_id=task_id,
            paths=paths,
            task_name=task_name,
            backend=backend,
            parse_method=parse_method,
            file_names=pdf_file_names,
            request_options=request_options,
        )
        await persist_task_state(task_state)

        asyncio.create_task(
            run_parse_task(
                task_id=task_id,
                pdf_file_names=pdf_file_names,
                pdf_bytes_list=pdf_bytes_list,
                actual_lang_list=actual_lang_list,
                backend=backend,
                parse_method=parse_method,
                formula_enable=formula_enable,
                table_enable=table_enable,
                server_url=server_url,
                return_md=return_md,
                return_middle_json=return_middle_json,
                return_model_output=return_model_output,
                return_content_list=return_content_list,
                return_images=return_images,
                start_page_id=start_page_id,
                end_page_id=end_page_id,
                config=config,
            )
        )

        return JSONResponse(
            status_code=202,
            content={
                "task_id": task_id,
                "status": "queued",
                "status_url": f"/file_parse_status/{task_id}",
                "result_url": f"/file_parse_result/{task_id}",
                "download_url": f"/file_parse_download/{task_id}",
                "files_url": f"/file_parse_files/{task_id}",
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(e)
        raise HTTPException(status_code=500, detail=f"Failed to create task: {str(e)}")


@app.get(path="/file_parse_status/{task_id}")
async def file_parse_status(task_id: str):
    task_state = await load_task_state(task_id)
    return JSONResponse(status_code=200, content=task_state)


@app.get(path="/file_parse_tasks")
async def file_parse_tasks(limit: int = 200):
    tasks = list_task_states(limit=limit)
    return JSONResponse(
        status_code=200,
        content={
            "tasks": tasks,
            "count": len(tasks),
        },
    )


@app.delete(path="/file_parse_task/{task_id}")
async def file_parse_task_delete(task_id: str):
    task_state = await load_task_state(task_id)
    if task_state["status"] in ("queued", "running"):
        raise HTTPException(
            status_code=409,
            detail=f"Task is still active and cannot be deleted: {task_id}",
        )

    cleanup_file(task_state["task_root"])
    async with _task_store_lock:
        _task_store.pop(task_id, None)

    return JSONResponse(
        status_code=200,
        content={
            "task_id": task_id,
            "deleted": True,
        },
    )


@app.get(path="/file_parse_result/{task_id}")
async def file_parse_result(task_id: str):
    task_state = await load_task_state(task_id)
    if task_state["status"] == "error":
        return JSONResponse(status_code=500, content=task_state)
    if task_state["status"] not in ("done", "partial_success"):
        return JSONResponse(status_code=202, content=task_state)

    response_path = task_state["response_file"]
    if not os.path.exists(response_path):
        raise HTTPException(status_code=404, detail="Task response not found")

    return JSONResponse(
        status_code=200,
        content={
            "task_id": task_id,
            "status": task_state["status"],
            "files": task_state["files"],
            "result": read_json_file(response_path),
        },
    )


@app.get(path="/file_parse_download/{task_id}")
async def file_parse_download(task_id: str):
    task_state = await load_task_state(task_id)
    if task_state["status"] not in ("done", "partial_success"):
        return JSONResponse(status_code=202, content=task_state)

    zip_path = task_state["zip_file"]
    if not os.path.exists(zip_path):
        raise HTTPException(status_code=404, detail="Task archive not found")

    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"mineru-task-{task_id}.zip",
    )


@app.get(path="/file_parse_files/{task_id}")
async def file_parse_files(task_id: str):
    task_state = await load_task_state(task_id)
    return JSONResponse(
        status_code=200,
        content={
            "task_id": task_id,
            "status": task_state["status"],
            "result_dir": task_state["result_dir"],
            "files": task_state["files"],
        },
    )


@app.get(path="/file_parse_file/{task_id}")
async def file_parse_file(task_id: str, path: str):
    task_state = await load_task_state(task_id)
    if task_state["status"] not in ("done", "partial_success"):
        return JSONResponse(status_code=202, content=task_state)

    relative_path = sanitize_relative_path(path)
    abs_path = os.path.join(task_state["result_dir"], relative_path)
    if not os.path.exists(abs_path):
        raise HTTPException(status_code=404, detail="Requested file not found")

    return FileResponse(path=abs_path, filename=os.path.basename(abs_path))


@click.command(
    context_settings=dict(ignore_unknown_options=True, allow_extra_args=True)
)
@click.pass_context
@click.option("--host", default="127.0.0.1", help="Server host (default: 127.0.0.1)")
@click.option("--port", default=8000, type=int, help="Server port (default: 8000)")
@click.option("--reload", is_flag=True, help="Enable auto-reload (development mode)")
def main(ctx, host, port, reload, **kwargs):
    kwargs.update(arg_parse(ctx))

    # 将配置参数存储到应用状态中
    app.state.config = kwargs

    # 将 CLI 的并发参数同步到环境变量，确保 uvicorn 重载子进程可见
    try:
        mcr = int(kwargs.get("mineru_api_max_concurrent_requests", 0) or 0)
    except ValueError:
        mcr = 0
    os.environ["MINERU_API_MAX_CONCURRENT_REQUESTS"] = str(mcr)

    """启动MinerU FastAPI服务器的命令行入口"""
    print(f"Start MinerU FastAPI Service: http://{host}:{port}")
    print(f"API documentation: http://{host}:{port}/docs")

    uvicorn.run("mineru.cli.fast_api:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    main()
