from core.utils import subprocess_utils as subprocess
import os

from core.backends.tts_backend import find_voice, get_piper_binary
from core.utils.text_utils import sanitize_extracted_text


SPEECH_TIMEOUT_S = 60 * 60          # a long chapter on a slow laptop


def _path_from(folder, path):
    """Short relative path: Piper on Windows may not read a path with accented letters."""
    try:
        return os.path.relpath(path, folder)
    except ValueError:                 # another drive
        return path


def generate_audio(text, output_filepath, voice_file="voice1.onnx", speed=1.0, progress_callback=None):
    try:
        if progress_callback:
            progress_callback("Initializing Piper TTS engine...")

        piper_cmd = get_piper_binary()
        if not piper_cmd:
            return "The Piper speech program is not installed. Install it in Settings → AI Setup."

        # Setup absolute paths
        output_filepath = os.path.abspath(output_filepath)
        
        model_path = find_voice(voice_file)
        if not model_path:
            return f"The voice “{os.path.basename(voice_file)}” is not installed. Download one in Settings → AI Setup."

        clean_text = sanitize_extracted_text(text, collapse_whitespace=True)
        if not clean_text:
            return "No valid text remained after cleaning the extracted PDF text."

        # Keep Piper line handling predictable and sanitize each line again defensively.
        cleaned_lines = [sanitize_extracted_text(line, collapse_whitespace=True) for line in clean_text.splitlines()]
        clean_text = "\n".join([line for line in cleaned_lines if line])
        if clean_text:
            clean_text += "\n"
        else:
            return "No valid text remained after cleaning the extracted PDF text."

        if progress_callback:
            progress_callback(f"Generating audio...")

        work_dir = os.path.dirname(output_filepath)
        command = [piper_cmd, "--model", _path_from(work_dir, model_path),
                   "--output_file", os.path.basename(output_filepath)]

        # Adjust piper speed (Piper uses length_scale, where lower is faster. 1.0 is normal)
        if speed != 1.0:
            piper_speed = 1.0 / speed
            command.extend(["--length_scale", str(piper_speed)])

        run_env = os.environ.copy()
        # Force UTF-8 stdio in Piper process to prevent surrogateescape artifacts on Windows code pages.
        run_env["PYTHONIOENCODING"] = "utf-8"
        run_env["PYTHONUTF8"] = "1"

        result = subprocess.run(
            command,
            input=clean_text.encode("utf-8"),
            capture_output=True,
            check=False,
            env=run_env,
            cwd=work_dir,
            timeout=SPEECH_TIMEOUT_S,
        )

        if result.returncode != 0:
            stderr_text = result.stderr.decode("utf-8", errors="replace").strip()
            return f"System Error from Piper ({os.path.basename(piper_cmd)}):\n{stderr_text}"

        if progress_callback:
            progress_callback("Done!")

        return True

    except PermissionError as e:
        return f"Permission Error: {str(e)}\n(Cannot save audio file in this folder.)"
    except Exception as e:
        return f"Unexpected Error: {type(e).__name__} - {str(e)}"