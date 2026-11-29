import io
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import requests
import torch
import uvicorn
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles

# Global control flags
abort_event = threading.Event()
# The model is not thread-safe and generation settings live on the model instance,
# so generations are serialized.
generation_lock = threading.Lock()

MIN_TEMPERATURE, MAX_TEMPERATURE = 0.0, 2.0
MIN_LSD_STEPS, MAX_LSD_STEPS = 1, 8

# Pocket TTS imports
from pocket_tts.models.tts_model import TTSModel
from pocket_tts.utils.utils import _ORIGINS_OF_PREDEFINED_VOICES

# Global model
tts_model: Optional[TTSModel] = None
default_temperature: float = 0.3
default_lsd_steps: int = 1


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global tts_model, default_temperature, default_lsd_steps

    print("Initializing Pocket TTS Web UI...")

    print("Loading Model...")
    try:
        model = TTSModel.load_model(language="english")
        default_temperature = model.temp
        default_lsd_steps = model.sampler_decode_steps
        tts_model = model
        print("Model Loaded Successfully!")

    except Exception as e:
        print(f"Failed to load model: {e}")
        import traceback
        traceback.print_exc()

    yield

    print("Shutting down")


app = FastAPI(title="Pocket TTS Local", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/")
async def root():
    return FileResponse(Path(__file__).parent / "static/index.html")


@app.get("/api/voices")
async def get_voices():
    # Return available predefined voices
    return {"voices": list(_ORIGINS_OF_PREDEFINED_VOICES.keys())}


@app.get("/api/status")
async def status():
    return {
        "status": "ready" if tts_model else "model_not_loaded",
        "has_voice_cloning": tts_model.has_voice_cloning if tts_model else False
    }


@app.post("/api/stop")
async def stop_generation():
    print("Stop request received")
    abort_event.set()
    return {"status": "stopped"}


@app.post("/api/generate")
async def generate(
        text: str = Form(...),
        voice: Optional[str] = Form(None),
        file: Optional[UploadFile] = File(None),
        url: Optional[str] = Form(None),
        seed: Optional[int] = Form(None),
        temperature: Optional[float] = Form(None),
        lsd_steps: Optional[int] = Form(None)
):
    model = tts_model
    if model is None:
        raise HTTPException(status_code=503, detail="Model not loaded")

    if temperature is None:
        temperature = default_temperature
    elif not MIN_TEMPERATURE <= temperature <= MAX_TEMPERATURE:
        raise HTTPException(
            status_code=400,
            detail=f"temperature must be between {MIN_TEMPERATURE} and {MAX_TEMPERATURE}"
        )

    if lsd_steps is None:
        lsd_steps = default_lsd_steps
    elif not MIN_LSD_STEPS <= lsd_steps <= MAX_LSD_STEPS:
        raise HTTPException(
            status_code=400,
            detail=f"lsd_steps must be between {MIN_LSD_STEPS} and {MAX_LSD_STEPS}"
        )

    model_state = None
    abort_event.clear()

    # Determine voice
    if file or url:
        # Load audio from file OR URL for cloning
        import tempfile

        tmp_path = None

        try:
            if file:
                suffix = Path(file.filename).suffix or ".wav"
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    content = await file.read()
                    tmp.write(content)
                    tmp_path = Path(tmp.name)
                print(f"Received file: {file.filename}, size: {len(content)} bytes, saved to {tmp_path}")

            elif url:
                # Download from URL
                print(f"Downloading voice from URL: {url}")
                try:
                    response = requests.get(url, timeout=30)
                    response.raise_for_status()

                    # Try to guess extension from url or content-type
                    import mimetypes
                    content_type = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    ext = mimetypes.guess_extension(content_type) if content_type.startswith('audio/') else None

                    if not ext:
                        if url.lower().endswith('.mp3'):
                            ext = '.mp3'
                        elif url.lower().endswith('.wav'):
                            ext = '.wav'
                        elif url.lower().endswith('.ogg'):
                            ext = '.ogg'
                        else:
                            ext = '.wav'

                    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
                        tmp.write(response.content)
                        tmp_path = Path(tmp.name)
                    print(f"Downloaded file from URL, size: {len(response.content)} bytes, saved to {tmp_path}")
                except Exception as e:
                    raise HTTPException(status_code=400, detail=f"Failed to download audio from URL: {str(e)}")

            # Use library truncate
            model_state = model.get_state_for_audio_prompt(tmp_path, truncate=True)
            print("Successfully created model state from audio file")

        except HTTPException:
            raise
        except Exception as e:
            print(f"Error creating state from audio: {e}")
            import traceback
            traceback.print_exc()
            raise HTTPException(status_code=400, detail=f"Error processing voice file: {str(e)}")
        finally:
            # Best effort cleanup with GC for Windows file locks
            if tmp_path:
                try:
                    if tmp_path.exists():
                        import gc
                        gc.collect()
                        os.unlink(tmp_path)
                except Exception as e:
                    print(f"Failed to delete temp file {tmp_path}: {e}")
    elif voice:
        # Predefined voice
        if voice not in _ORIGINS_OF_PREDEFINED_VOICES:
            raise HTTPException(status_code=400, detail="Unknown voice")
        # Pass the voice name directly so the model knows it's a predefined voice
        model_state = model.get_state_for_audio_prompt(voice, truncate=True)
    else:
        # Default voice
        model_state = model.get_state_for_audio_prompt('alba', truncate=True)

    # Buffer audio in memory to ensure correct WAV header
    # This avoids browser issues with streaming WAVs having incorrect duration in header
    import wave

    # We run generation in a thread to not block the event loop, 
    # but we wait for it to finish before sending response.
    # ideally we'd use run_in_executor

    output_buffer = io.BytesIO()

    def generate_to_buffer(state, prompt, buffer, gen_seed, temp, steps) -> bool:
        """Returns False if generation was aborted. Exceptions propagate to the caller."""
        with generation_lock:
            if gen_seed is not None:
                print(f"Setting seed to: {gen_seed}")
                torch.manual_seed(gen_seed)

            # The library reads these attributes at every generation step
            model.temp = temp
            model.sampler_decode_steps = steps

            # Generate all chunks
            chunks = []
            print(f"Generating for: {prompt[:20]}... (temperature={temp}, lsd_steps={steps})")

            for chunk in model.generate_audio_stream(
                    model_state=state,
                    text_to_generate=prompt,
                    stop=abort_event
            ):
                chunks.append(chunk)

            if abort_event.is_set():
                print("Generation aborted by user")
                return False

            print(f"Generated {len(chunks)} chunks.")

            # Write to buffer with correct header
            with wave.open(buffer, "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)  # 16-bit
                wav_file.setframerate(model.sample_rate)

                # Convert and write all chunks
                for chunk in chunks:
                    chunk_int16 = (chunk.clamp(-1, 1) * 32767).short()
                    chunk_bytes = chunk_int16.detach().cpu().numpy().tobytes()
                    wav_file.writeframes(chunk_bytes)

            print("Generation and write complete.")
            return True

    # Run in thread
    import asyncio
    try:
        completed = await asyncio.to_thread(
            generate_to_buffer, model_state, text, output_buffer, seed, temperature, lsd_steps
        )
    except Exception as e:
        print(f"Error in generation: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Error generating audio: {str(e)}")

    if not completed:
        # The client has already aborted the request
        return Response(status_code=204)

    output_buffer.seek(0)
    data = output_buffer.read()

    return StreamingResponse(
        io.BytesIO(data),
        media_type="audio/wav",
        headers={
            "Content-Disposition": "attachment; filename=output.wav",
            "Content-Length": str(len(data))
        }
    )


if __name__ == "__main__":
    from open_browser import open_browser_when_ready

    threading.Thread(
        target=open_browser_when_ready, args=("http://localhost:8000",), daemon=True
    ).start()
    uvicorn.run(app, host="localhost", port=8000)
