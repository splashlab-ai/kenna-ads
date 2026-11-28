"""Upload a selected local video to a Meta ad account in server-specified ranges."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import stat
from urllib.parse import urlencode
from urllib.request import Request


BLOCK_SIZE = 1024 * 1024
VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime"}


@contextmanager
def open_video(path):
    path = Path(path).expanduser()
    suffix = path.suffix.lower()
    if suffix not in VIDEO_TYPES or not path.name.isprintable():
        raise ValueError("Select a local MP4 or MOV video.")
    # Opening a named pipe normally blocks before fstat can reject it.
    def nonblocking(name, flags):
        return os.open(name, flags | getattr(os, "O_NONBLOCK", 0))

    with open(path, "rb", opener=nonblocking) as stream:
        meta = os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size < 8:
            raise ValueError("Select a nonempty regular video file.")
        # MOV atoms may precede ftyp, or an older QuickTime movie may omit it.
        atom = stream.read(8)[4:8]
        if atom not in {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot", b"uuid",
                        b"styp", b"sidx", b"moof"}:
            raise ValueError("The file does not have a recognized MP4 or MOV container header.")
        stream.seek(0)
        yield path, stream, meta


def _offsets(result, size):
    try:
        raw = [str(result[key]) for key in ("start_offset", "end_offset")]
        if any(not re.fullmatch("[0-9]{1,20}", offset) for offset in raw):
            raise ValueError()
        start, end = map(int, raw)
    except (KeyError, ValueError, TypeError):
        raise ValueError("Meta returned invalid video transfer offsets.") from None
    if not (0 <= start <= end <= size):
        raise ValueError("Meta returned video transfer offsets outside the selected file.")
    return start, end


def _chunk_body(prefix, stream, length, suffix):
    yield prefix
    while length:
        block = stream.read(min(length, BLOCK_SIZE))
        if not block:
            raise ValueError("The selected video changed during upload.")
        yield block
        length -= len(block)
    yield suffix


def upload_video(provider, account_id, file_path):
    from .providers import API_ROOT, AuthExpired, RejectedWrite, _object_id

    url = API_ROOT.replace("://graph.", "://graph-video.") + account_id + "/advideos"

    def post(fields, stream=None, length=0, extension=None):
        if stream is None:
            body = urlencode(fields).encode()
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
        else:
            boundary = secrets.token_hex(24)
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                     for k, v in fields.items()]
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="video_file_chunk"; '
                         f'filename="video{extension}"\r\nContent-Type: {VIDEO_TYPES[extension]}\r\n\r\n')
            prefix = "".join(parts).encode("ascii")
            suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
            body = _chunk_body(prefix, stream, length, suffix)
            headers = {"Content-Type": f"multipart/form-data; boundary={boundary}",
                       "Content-Length": str(len(prefix) + length + len(suffix))}
        headers["Authorization"] = "Bearer " + provider._token
        request = Request(url, data=body, headers=headers, method="POST")
        return provider._request_json(request, timeout=120)

    with open_video(file_path) as (path, stream, meta):
        video_id = None
        try:
            started = post({"upload_phase": "start", "file_size": meta.st_size})
            video_id = _object_id(str(started.get("video_id")))
            session = _object_id(str(started.get("upload_session_id")))
            start, end = _offsets(started, meta.st_size)
            if start != 0:
                raise ValueError("Unexpected first video transfer offset.")
            while start < end:
                stream.seek(start)
                reply = post({"upload_phase": "transfer", "upload_session_id": session, "start_offset": start},
                             stream, end - start, path.suffix.lower())
                next_start, next_end = _offsets(reply, meta.st_size)
                if next_start != end:
                    raise ValueError("Meta did not acknowledge the requested video range.")
                start, end = next_start, next_end
            final = os.fstat(stream.fileno())
            if end != meta.st_size or final.st_size != meta.st_size or final.st_mtime_ns != meta.st_mtime_ns:
                raise ValueError("Meta received an incomplete file or the selected file changed.")
            result = post({"upload_phase": "finish", "upload_session_id": session, "title": path.name[:254]})
            if result.get("success") is not True:
                raise ValueError("Meta did not acknowledge the end of the video upload.")
        except (OSError, RuntimeError, ValueError) as exc:
            target = f"video {video_id}" if video_id is not None else "the account's videos"
            msg = f"Video upload did not complete with a verified acknowledgement. Check {target} before retrying."
            if isinstance(exc, AuthExpired):
                raise AuthExpired(f"{msg} Reconnect your Meta account.") from None
            if isinstance(exc, RejectedWrite):
                raise ValueError(f"{msg} {exc}") from None
            raise ValueError(msg) from None
    return {"mode": "meta", "account_id": account_id, "filename": path.name,
            "video_id": video_id, "upload_status": "uploaded", "video_status": "unknown"}


def video_status(row):
    status = row.get("status")
    value = status.get("video_status") if isinstance(status, dict) else None
    return value if value in ("ready", "processing", "error", "expired") else "unknown"
