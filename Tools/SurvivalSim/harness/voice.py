"""Local voice I/O: Windows SAPI text-to-speech for survivors, faster-whisper speech-to-text for the operator's mic."""
import logging
import os
import queue
import tempfile
import threading

log = logging.getLogger("voice")


class Voice:
    def __init__(self, cfg, agent_specs):
        self.cfg = cfg
        self.enabled = cfg.get("tts_enabled", True)
        self.q = queue.Queue(maxsize=6)
        self.agent_order = [a["id"] for a in agent_specs]
        self.agent_gender = {a["id"]: ("f" if a["mesh"] == "quinn" else "m") for a in agent_specs}
        self._stt = None
        self._stt_lock = threading.Lock()
        threading.Thread(target=self._tts_thread, daemon=True).start()

    # ------------------------------------------------------------------ TTS
    def say(self, who, text):
        if not self.enabled:
            return
        try:
            self.q.put_nowait((who, text))
        except queue.Full:
            pass  # drop lines rather than lag behind the action

    def _tts_thread(self):
        try:
            import pyttsx3
            engine = pyttsx3.init()
            voices = engine.getProperty("voices")
        except Exception as e:
            log.warning("TTS unavailable: %s", e)
            return
        fem = [v for v in voices if any(k in (v.name or "").lower() for k in ("zira", "hazel", "susan", "female", "aria", "jenny"))]
        mal = [v for v in voices if v not in fem]
        log.info("TTS voices: %s", [v.name for v in voices])
        base_rate = self.cfg.get("tts_rate", 175)
        while True:
            who, text = self.q.get()
            if not self.enabled:
                continue
            idx = self.agent_order.index(who) if who in self.agent_order else 0
            pool = (fem if self.agent_gender.get(who) == "f" else mal) or voices
            v = pool[idx % len(pool)]
            try:
                engine.setProperty("voice", v.id)
                engine.setProperty("rate", base_rate + (idx % 3) * 12 - 12)
                engine.say(text)
                engine.runAndWait()
            except Exception as e:
                log.warning("TTS failed: %s", e)

    # ------------------------------------------------------------------ STT
    def transcribe(self, audio_bytes, suffix=".webm"):
        with self._stt_lock:
            if self._stt is None:
                from faster_whisper import WhisperModel
                log.info("loading whisper model %s (first use downloads it)", self.cfg.get("stt_model", "small"))
                self._stt = WhisperModel(self.cfg.get("stt_model", "small"), device=self.cfg.get("stt_device", "cpu"),
                                         compute_type=self.cfg.get("stt_compute_type", "int8"))
            fd, path = tempfile.mkstemp(suffix=suffix)
            with os.fdopen(fd, "wb") as f:
                f.write(audio_bytes)
            try:
                segs, info = self._stt.transcribe(path, beam_size=1, vad_filter=True)
                return " ".join(s.text.strip() for s in segs).strip()
            finally:
                os.remove(path)
