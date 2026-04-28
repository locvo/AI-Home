import asyncio
import json
import websockets
import numpy as np
import io
import paho.mqtt.client as mqtt
from ollama import AsyncClient
from gtts import gTTS
from pydub import AudioSegment
from faster_whisper import WhisperModel
from fuzzywuzzy import fuzz
import webrtcvad
import time

# --- CẤU HÌNH MQTT ---
MQTT_BROKER = "localhost" 
MQTT_PORT = 1883
mqtt_client = mqtt.Client()

def on_connect(client, userdata, flags, rc):
    print(f"[*] MQTT Connected with result code {rc}")

mqtt_client.on_connect = on_connect
mqtt_client.connect(MQTT_BROKER, MQTT_PORT, 60)
mqtt_client.loop_start() 

# --- CONFIG AI ---
vad = webrtcvad.Vad(2)
OLLAMA_MODEL = "qwen2.5:1.5b"
RMS_THRESHOLD = 0.007
SAMPLE_RATE = 16000
WAKE_WORD = ["mst", "MST", "ST", "ét tê", "mờ ét tê", "em ét tê", "em ét ti", "mở đèn", "bật đèn"]

# Ánh xạ thiết bị sang Topic MQTT (Khớp với code ESP32 của bạn)
MQTT_TOPICS = {
    "khach": "home/khach/switch",
    "bep": "home/bep/switch",
    "ngu": "home/ngu/switch",
    "all": "home/all/switch"
}

print("--- Home Assistant MST-2025 ---")
model_asr = WhisperModel("small", device="cpu", compute_type="int8", download_root="./whisper_model")

async def text_to_pcm_bytes(text):
    try:
        tts = gTTS(text=text, lang='vi')
        mp3_fp = io.BytesIO()
        tts.write_to_fp(mp3_fp)
        mp3_fp.seek(0)
        audio = AudioSegment.from_file(mp3_fp, format="mp3")
        if len(text) > 9:
            audio = audio.speedup(playback_speed=1.2, chunk_size=150, crossfade=25)
        audio = audio.normalize()
        audio = audio + 7 
        audio = audio.set_frame_rate(SAMPLE_RATE).set_channels(1).set_sample_width(2)
        return audio.raw_data
    except Exception as e:
        print(f"Lỗi TTS: {e}")
        return None

is_ai_talking = False

async def handle_ai_logic(user_text, websocket):
    global is_ai_talking
    is_ai_talking = True 
    
    start_time = time.time()
    # 1. Làm sạch văn bản: xóa dấu chấm, phẩy và chuyển về chữ thường
    clean_text = user_text.lower().replace(".", "").replace(",", "").strip()
    
    best_match = None
    highest_score = 0
    
    # 2. Kiểm tra trực tiếp xem có từ khóa trong chuỗi không (nhanh hơn fuzz)
    for w in WAKE_WORD:
        if w in clean_text:
            best_match = w
            highest_score = 100
            break
            
    # 3. Nếu không tìm thấy trực tiếp, mới dùng fuzzy logic (độ nhạy 70)
    if not best_match:
        for w in WAKE_WORD:
            score = fuzz.partial_ratio(w, clean_text)
            if score > 70 and score > highest_score: 
                highest_score = score
                best_match = w
    
    if not best_match:
        print(f"[Bỏ qua] Không khớp từ khóa: '{clean_text}'")
        is_ai_talking = False
        return

    # Loại bỏ từ khóa khỏi câu lệnh để gửi cho Ollama xử lý nội dung chính
    command_text = clean_text.replace(best_match, "").strip()
    print(f"[Kích hoạt] Lệnh: {command_text} (Khớp: {best_match})")
    
    client = AsyncClient()
    system_prompt = (
        "Bạn là trợ lý ảo tên mờ ét tê. Nhiệm vụ của bạn là điều khiển nhà thông minh. "
        "DANH SÁCH THIẾT BỊ HỢP LỆ: 'khach', 'bep', 'ngu', 'all'. "
        "QUY TẮC BẮT BUỘC: "
            "- Nếu người dùng nói 'phòng khách' hoặc 'đèn khách' -> device: 'khach'. "
            "- Nếu nói 'nhà bếp', 'phòng bếp', 'đèn bếp' -> device: 'bep'. "
            "- Nếu nói 'phòng ngủ', 'đèn ngủ' -> device: 'ngu'. "
            "- Nếu nói 'hết', 'tất cả', 'mọi đèn' hoặc chỉ nói 'tắt đèn' mà không chỉ rõ phòng -> device: 'all'. "
            "- Luôn dùng state: 'on' (bật/mở) hoặc 'off' (tắt/ngắt). "
        "TRẢ VỀ JSON: {\"device\": \"...\", \"state\": \"...\", \"reply\": \"...\"}"
    )

    try:
        response = await client.chat(
            model=OLLAMA_MODEL, 
            format='json', 
            messages=[
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': command_text}
            ]
        )
        res_content = response['message']['content']
        data = json.loads(res_content)
    
        device = data.get("device", "unknown")
        state = data.get("state", "off")
        
        # --- ĐIỀU KHIỂN MQTT (Khớp hoàn toàn với Topic ESP32) ---
        target_topic = MQTT_TOPICS.get(device)
        if target_topic:
            mqtt_client.publish(target_topic, state)
            print(f"[MQTT] Đã gửi: {state} -> {target_topic} (Time: {time.time()-start_time:.2f}s)")
        
        # --- GỬI ÂM THANH PHẢN HỒI (Tối ưu cho C3 Mini) ---
        if "reply" in data:
            pcm_data = await text_to_pcm_bytes(data["reply"])
            if pcm_data:
                # CHUNK_SIZE nhỏ (256) giúp ESP32-C3 không bị treo handshake
                SAFE_CHUNK = 256 
                for i in range(0, len(pcm_data), SAFE_CHUNK):
                    #if websocket.closed: break
                    try:
                        await websocket.send(pcm_data[i:i + SAFE_CHUNK])
                        # Nghỉ 5ms để chip C3 kịp đẩy dữ liệu ra loa (I2S)
                        await asyncio.sleep(0.005) 
                    except Exception:
                        print("[-] Kết nối WebSocket bị ngắt khi đang gửi âm thanh.")
                        break
                
                print("[+] Đã phát âm thanh phản hồi.")
                
    except Exception as e:
        print(f"Lỗi AI Logic: {e}")
    finally:
        # Chờ thêm một chút để ESP32 phát hết âm thanh rồi mới mở lại Mic
        await asyncio.sleep(0.8) 
        is_ai_talking = False

def is_speech(audio_data, sample_rate=16000):
    frame_duration = 30 
    frame_size = int(sample_rate * frame_duration / 1000) * 2
    speech_frames = 0
    total_frames = 0
    for i in range(0, len(audio_data) - frame_size, frame_size):
        frame = audio_data[i:i + frame_size]
        if vad.is_speech(frame, sample_rate):
            speech_frames += 1
        total_frames += 1
    return (speech_frames / total_frames) > 0.6 if total_frames > 0 else False

async def handler(websocket):
    print(f"\n[+] ESP32 Connected: {websocket.remote_address}")
    audio_buffer = bytearray()
    
    try:
        async for message in websocket:
            if is_ai_talking and isinstance(message, bytes):
                continue

            if isinstance(message, str) and message == "ESP_READY_GREETING":
                greeting = "Hệ thống mờ ét tê đã sẵn sàng cho anh Lộc và anh Trí sử dụng!"
                pcm = await text_to_pcm_bytes(greeting)
                if pcm:
                    for i in range(0, len(pcm), 256):
                        await websocket.send(pcm[i:i + 256])
                        await asyncio.sleep(0.005)
                continue
            
            if isinstance(message, bytes):
                audio_buffer.extend(message)
                
                # Xử lý khi buffer đủ 1.5 giây dữ liệu
                if len(audio_buffer) >= 48000:
                    audio_np = np.frombuffer(audio_buffer, dtype=np.int16).astype(np.float32) / 32768.0
                    rms = np.sqrt(np.mean((audio_np*3)**2))
                    
                    # Dòng Debug để kiểm tra Micro
                    print(f"[*] Mic Level: {rms:.5f}", end='\r')
                    
                    if rms > RMS_THRESHOLD:
                        if is_speech(bytes(audio_buffer), 16000):
                            print(f"\n[*] Mic Level: {rms:.5f} -> Nhận diện...")
                            segments, _ = model_asr.transcribe(audio_np, language="vi", beam_size=1)
                            user_text = " ".join([s.text for s in segments]).strip()
                            
                            if len(user_text) > 2:
                                print(f"[User]: {user_text}")
                                # Không dùng await trực tiếp để không block việc nhận audio tiếp theo
                                asyncio.create_task(handle_ai_logic(user_text, websocket))
                    
                    audio_buffer.clear()
                    
    except Exception as e:
        print(f"\n[-] Connection Error: {e}")
    finally:
        audio_buffer.clear()

async def main():
    async with websockets.serve(
            handler, "0.0.0.0", 8000,
            max_size=20000000,
            ping_interval=None,
            ping_timeout=None):
        print("--- Server READY tại port 8000 (MQTT: 1883) ---")
        await asyncio.Future()

if __name__ == "__main__":
    # Sửa lỗi cú pháp async asyncio.run
    asyncio.run(main())