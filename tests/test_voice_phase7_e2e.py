from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import random
import wave

from fastapi.testclient import TestClient
import pytest
import requests

from backend import database, extractor, ledger, main, pipeline, reminders, routes, stt, tts


def _make_wav_bytes(duration_seconds: float = 0.25, *, silent: bool = False, noisy: bool = False) -> bytes:
    sample_rate = 16000
    total_frames = int(sample_rate * duration_seconds)
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        if silent:
            wf.writeframes(b"\x00\x00" * total_frames)
        elif noisy:
            rng = random.Random(42)
            frames = b"".join(
                int(rng.randint(-12000, 12000)).to_bytes(2, "little", signed=True)
                for _ in range(min(total_frames, 4000))
            )
            wf.writeframes(frames)
        else:
            frames = (b"\x10\x05\xf0\xfa" * (total_frames // 2 + 1))[: total_frames * 2]
            wf.writeframes(frames)
    return buf.getvalue()


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "phase7_voice.db")
    monkeypatch.setattr(routes, "VOICE_LOG_PATH", tmp_path / "voice_requests.jsonl")
    tts.clear_cache()
    database.init_db()
    return TestClient(main.app)


def test_telugu_english_mixed_and_different_speakers_complete_credit_payment_purchase_order_flows(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    lakshmi_id = ledger.add_customer("Lakshmi")

    wav_te = _make_wav_bytes(0.2)
    wav_en = _make_wav_bytes(0.3)
    wav_mixed = _make_wav_bytes(0.25)

    speaker_transcripts = iter(
        [
            "రమేష్ కి 500 రూపాయలు అప్పు రాయి",  # 1. Telugu credit
            "అవును",  # confirm
            "Ramesh paid 200 rupees",  # 2. English payment
            "avunu",  # confirm
            "Oil purchase list lo add chey",  # 3. Tenglish purchase
            "Tomorrow Lakshmi ki 2 kg chocolate cake order note chey",  # 4. Tenglish order
        ]
    )
    monkeypatch.setattr(stt, "transcribe", lambda *_a, **_kw: next(speaker_transcripts))
    monkeypatch.setattr(tts, "speak", lambda text, lang: f"{lang}:{text}".encode("utf-8"))

    def fake_extract_tx(text: str, **_kw):
        if "అప్పు" in text:
            return {
                "intent": "add_credit",
                "customer_name": "Ramesh",
                "amount": 500,
                "items": [],
                "confidence": "high",
                "amount_ambiguous": False,
                "description": None,
            }
        if "paid" in text.lower():
            return {
                "intent": "add_payment",
                "customer_name": "Ramesh",
                "amount": 200,
                "items": [],
                "confidence": "high",
                "amount_ambiguous": False,
                "description": None,
            }
        return {
            "intent": "unknown",
            "customer_name": None,
            "amount": None,
            "items": [],
            "confidence": "low",
            "amount_ambiguous": False,
            "description": None,
        }

    def fake_extract_cmd(text: str, **_kw):
        if "purchase list" in text.lower():
            return {
                "intent": "ADD_PURCHASE_ITEM",
                "items": [{"name": "Oil", "quantity": None, "unit": None}],
                "confidence": "high",
            }
        return {
            "intent": "CREATE_ORDER",
            "customer_name": "Lakshmi",
            "items": [{"name": "chocolate cake", "quantity": 2, "unit": "kg"}],
            "required_date": "tomorrow",
            "confidence": "high",
        }

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", fake_extract_tx)
    monkeypatch.setattr(pipeline.extractor, "extract_command", fake_extract_cmd)

    # 1. Telugu credit + spoken confirmation
    c_resp = client.post(
        "/api/voice",
        files={"audio_file": ("te.wav", wav_te, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert c_resp.status_code == 200
    c_body = c_resp.json()
    assert c_body["transcript"] == "రమేష్ కి 500 రూపాయలు అప్పు రాయి"
    assert c_body["result"]["status"] == "confirmation_required"
    assert c_body["timings_ms"]["total"] < 6000
    pending_credit_id = c_body["result"]["pending_id"]

    c_conf = client.post(
        "/api/voice",
        files={"audio_file": ("avunu.wav", wav_te, "audio/wav")},
        data={"pending_id": str(pending_credit_id), "language": "te-IN"},
    )
    assert c_conf.status_code == 200
    assert c_conf.json()["result"]["status"] == "confirmed"
    assert ledger.get_balance(ramesh_id) == 500

    # 2. English payment + spoken confirmation
    p_resp = client.post(
        "/api/voice",
        files={"audio_file": ("en.wav", wav_en, "audio/wav")},
        data={"language": "en-IN"},
    )
    assert p_resp.status_code == 200
    assert p_resp.json()["result"]["status"] == "confirmation_required"
    pending_pay_id = p_resp.json()["result"]["pending_id"]

    p_conf = client.post(
        "/api/voice",
        files={"audio_file": ("yes.wav", wav_en, "audio/wav")},
        data={"pending_id": str(pending_pay_id), "language": "en-IN"},
    )
    assert p_conf.status_code == 200
    assert p_conf.json()["result"]["status"] == "confirmed"
    assert ledger.get_balance(ramesh_id) == 300

    # 3. Tenglish purchase list
    pur_resp = client.post(
        "/api/voice",
        files={"audio_file": ("mix1.wav", wav_mixed, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert pur_resp.status_code == 200
    assert pur_resp.json()["result"]["status"] == "purchase_items_added"
    assert [r["item_name"] for r in reminders.list_reminders()] == ["Oil"]

    # 4. Tenglish order creation
    ord_resp = client.post(
        "/api/voice",
        files={"audio_file": ("mix2.wav", wav_mixed, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert ord_resp.status_code == 200
    assert ord_resp.json()["result"]["status"] == "order_created"
    assert ord_resp.json()["result"]["order"]["customer_id"] == lakshmi_id


def test_silence_noise_long_recordings_and_incorrect_recognition(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    silent_wav = _make_wav_bytes(0.2, silent=True)
    noisy_wav = _make_wav_bytes(0.2, noisy=True)
    long_wav = _make_wav_bytes(2.0)  # valid multi-second WAV

    # 1. Silence -> empty transcript (stripped by stt.transcribe) -> status="unclear", zero DB mutations
    monkeypatch.setattr(stt, "transcribe", lambda *_a, **_kw: "")
    sil_resp = client.post(
        "/api/voice",
        files={"audio_file": ("silence.wav", silent_wav, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert sil_resp.status_code == 200
    assert sil_resp.json()["result"]["status"] == "unclear"

    # 2. Noisy environment -> garbled / incorrect recognition -> unknown_intent safely
    monkeypatch.setattr(stt, "transcribe", lambda *_a, **_kw: "mm hmm static noise")
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda *_a, **_kw: {
            "intent": "unknown",
            "customer_name": None,
            "amount": None,
            "items": [],
            "confidence": "low",
            "amount_ambiguous": False,
            "description": None,
        },
    )
    noisy_resp = client.post(
        "/api/voice",
        files={"audio_file": ("noisy.wav", noisy_wav, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert noisy_resp.status_code == 200
    assert noisy_resp.json()["result"]["status"] == "unknown_intent"

    # 3. Long recording (valid WAV) + wrong recognized amount corrected before confirm
    monkeypatch.setattr(stt, "transcribe", lambda *_a, **_kw: "Ramesh ki 5000 appu rayi")
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda *_a, **_kw: {
            "intent": "add_credit",
            "customer_name": "Ramesh",
            "amount": 5000,
            "items": [],
            "confidence": "medium",
            "amount_ambiguous": False,
            "description": None,
        },
    )
    monkeypatch.setattr(tts, "speak", lambda text, lang: b"WAV" + text.encode("utf-8"))
    long_resp = client.post(
        "/api/voice",
        files={"audio_file": ("long.wav", long_wav, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert long_resp.status_code == 200
    pid = long_resp.json()["result"]["pending_id"]

    # User corrects misrecognized 5000 -> 500 before confirming
    assert client.patch(f"/api/pending/{pid}", json={"amount": "500"}).status_code == 200
    assert client.post(f"/api/confirm/{pid}").status_code == 200
    assert ledger.get_balance(ramesh_id) == 500

    # Oversized >15 MB audio rejected with 413
    oversized = b"0" * (15 * 1024 * 1024 + 1)
    big_resp = client.post(
        "/api/voice",
        files={"audio_file": ("huge.wav", oversized, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert big_resp.status_code == 413


def test_missing_api_keys_timeouts_tts_failure_and_repeated_submissions(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    wav = _make_wav_bytes(0.1)

    # 1. Missing PRISMA_API_KEY -> 503 stt_not_configured
    monkeypatch.setattr(stt, "load_dotenv", lambda **_kw: None)
    monkeypatch.delenv("PRISMA_API_KEY", raising=False)
    no_stt = client.post(
        "/api/voice",
        files={"audio_file": ("a.wav", wav, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert no_stt.status_code == 503
    assert no_stt.json()["result"]["error"] == "stt_not_configured"

    # 2. STT Timeout -> 504 stt_timeout
    monkeypatch.setenv("PRISMA_API_KEY", "test-prisma-key")
    monkeypatch.setattr(
        stt.requests,
        "post",
        lambda *_a, **_kw: (_ for _ in ()).throw(requests.Timeout("timed out")),
    )
    timeout_resp = client.post(
        "/api/voice",
        files={"audio_file": ("a.wav", wav, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert timeout_resp.status_code == 504
    assert timeout_resp.json()["result"]["error"] == "stt_timeout"

    # 3. Missing GEMINI_API_KEY -> 503 extraction_not_configured
    monkeypatch.setattr(stt, "transcribe", lambda *_a, **_kw: "Ramesh ki 100 appu")
    monkeypatch.setattr(extractor, "load_dotenv", lambda **_kw: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    no_gem = client.post(
        "/api/voice",
        files={"audio_file": ("a.wav", wav, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert no_gem.status_code == 503
    assert no_gem.json()["result"]["error"] == "gemini_not_configured"

    # 4. Missing TIMBRE_API_KEY (TTS failure) preserves pending/saved data and returns spoken_reply
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda *_a, **_kw: {
            "intent": "add_credit",
            "customer_name": "Ramesh",
            "amount": 100,
            "items": [],
            "confidence": "high",
            "amount_ambiguous": False,
            "description": None,
        },
    )
    monkeypatch.setattr(tts, "load_dotenv", lambda **_kw: None)
    monkeypatch.delenv("TIMBRE_API_KEY", raising=False)
    no_tts = client.post(
        "/api/voice",
        files={"audio_file": ("a.wav", wav, "audio/wav")},
        data={"language": "te-IN"},
    )
    assert no_tts.status_code == 200
    assert no_tts.json()["result"]["audio_error"] == "tts_unavailable"
    assert no_tts.json()["audio"] is None
    assert no_tts.json()["spoken_reply"]
    pid = no_tts.json()["result"]["pending_id"]

    # Confirm via spoken avunu, then repeat avunu -> 409 already_confirmed prevents double charge!
    monkeypatch.setattr(stt, "transcribe", lambda *_a, **_kw: "avunu")
    conf1 = client.post(
        "/api/voice",
        files={"audio_file": ("avunu.wav", wav, "audio/wav")},
        data={"pending_id": str(pid), "language": "te-IN"},
    )
    assert conf1.status_code == 200
    assert conf1.json()["result"]["status"] == "confirmed"
    assert ledger.get_balance(ramesh_id) == 100

    conf2 = client.post(
        "/api/voice",
        files={"audio_file": ("avunu.wav", wav, "audio/wav")},
        data={"pending_id": str(pid), "language": "te-IN"},
    )
    assert conf2.status_code == 409
    assert conf2.json()["result"]["status"] == "already_confirmed"
    assert ledger.get_balance(ramesh_id) == 100

    # 5. TTS caching avoids repeated Timbre HTTP calls for identical replies
    tts_http_calls = []
    monkeypatch.setenv("TIMBRE_API_KEY", "test-timbre-key")
    monkeypatch.setattr(
        tts.requests,
        "post",
        lambda *_a, **_kw: tts_http_calls.append(1) or SimpleNamespace(ok=True, content=b"WAVDATA"),
    )
    first_audio = tts.speak("లావాదేవీ సేవ్ చేయబడింది.", "te-IN")
    second_audio = tts.speak("లావాదేవీ సేవ్ చేయబడింది.", "te-IN")
    assert first_audio == second_audio == b"WAVDATA"
    assert len(tts_http_calls) == 1
