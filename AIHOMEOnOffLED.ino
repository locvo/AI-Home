#include <Arduino.h>
#include <WiFi.h>
#include <WebSocketsClient.h>
#include <ArduinoJson.h>
#include <driver/i2s.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <PubSubClient.h> // <-- THÊM THƯ VIỆN

// --- CONFIG WIFI & SERVER ---
const char* ssid = "Xuan Loc";
const char* password = "10101990";
const char* server_ip = "192.168.1.35";
const int server_port = 8000;
const int mqtt_port = 1883; // Cổng mặc định của Mosquitto

// --- PINOUT ---
#define OLED_SDA 4
#define OLED_SCL 5
#define LED_KHACH 8
#define LED_BEP 9
#define LED_NGU 20
#define MIC_SCK 1
#define MIC_WS  2
#define MIC_SD  10
#define SPK_BCLK 7
#define SPK_LRC 3
#define SPK_DIN 6

Adafruit_SSD1306 display(128, 64, &Wire, -1);
WebSocketsClient webSocket;
WiFiClient espClient;       // <-- THÊM CHO MQTT
PubSubClient mqttClient(espClient); // <-- THÊM CHO MQTT

#define BUFFER_SIZE 1024
uint8_t buffer[BUFFER_SIZE];

bool s1=0, s2=0, s3=0;
bool isSpeaking = false;
bool isProcessingAudio = false; 
unsigned long lastSpeakTime = 0;

void showMsg(String line1, String line2 = "") {
    display.clearDisplay();
    display.setCursor(15,0);
    display.setTextSize(2);
    display.println("MST 2025");
    display.setTextSize(1);
    display.println(line1);
    display.println("");
    display.println(line2);
    display.setCursor(0, 42);
    display.println("Group: X.Loc & M.Tri");
    display.setCursor(0, 55);
    display.printf("|Kh:%s|B:%s|Ng:%s|", 
               s1 ? "ON" : "OFF", 
               s2 ? "ON" : "OFF", 
               s3 ? "ON" : "OFF");
    display.display();
}

// --- LOGIC XỬ LÝ LỆNH TỪ MQTT ---
void mqttCallback(char* topic, byte* payload, unsigned int length) {
    String message;
    for (unsigned int i = 0; i < length; i++) message += (char)payload[i];
    
    Serial.printf("[MQTT] Topic: %s | Msg: %s\n", topic, message.c_str());
    bool isOn = (message == "on");
    String strTopic = String(topic);

    if (strTopic.indexOf("khach") >= 0) {
        s1 = isOn; digitalWrite(LED_KHACH, s1 ? HIGH : LOW);
        showMsg("MQTT OK", "Khach: " + message);
    } 
    else if (strTopic.indexOf("bep") >= 0) {
        s2 = isOn; digitalWrite(LED_BEP, s2 ? HIGH : LOW);
        showMsg("MQTT OK", "Bep: " + message);
    } 
    else if (strTopic.indexOf("ngu") >= 0) {
        s3 = isOn; digitalWrite(LED_NGU, s3 ? HIGH : LOW);
        showMsg("MQTT OK", "Ngu: " + message);
    }
    else if (strTopic.indexOf("all") >= 0) {
        s1 = s2 = s3 = isOn;
        digitalWrite(LED_KHACH, isOn ? HIGH : LOW);
        digitalWrite(LED_BEP, isOn ? HIGH : LOW);
        digitalWrite(LED_NGU, isOn ? HIGH : LOW);
        showMsg("MQTT ALL", message);
    }
}

void reconnectMQTT() {
    while (!mqttClient.connected()) {
        Serial.print("[MQTT] Connecting...");
        String clientId = "ESP32-MST-" + String(random(0xffff), HEX);
        if (mqttClient.connect(clientId.c_str())) {
            Serial.println("connected");
            // Subscribe vào các topic tương ứng với device trong JSON
            mqttClient.subscribe("home/khach/switch");
            mqttClient.subscribe("home/bep/switch");
            mqttClient.subscribe("home/ngu/switch");
            mqttClient.subscribe("home/all/switch");
        } else {
            Serial.print("failed, rc=");
            Serial.print(mqttClient.state());
            Serial.println(" try again in 5s");
            delay(5000);
        }
    }
}

// Giữ lại handleJson để dự phòng nếu Server vẫn gửi qua WebSocket
void handleJson(String payload) {
    int startIdx = payload.indexOf('{');
    int endIdx = payload.lastIndexOf('}');
    if (startIdx == -1 || endIdx == -1) return;
    String cleanJson = payload.substring(startIdx, endIdx + 1);

    StaticJsonDocument<512> doc;
    DeserializationError error = deserializeJson(doc, cleanJson);
    if (error) return;

    if (doc.containsKey("command")) {
        // Thực hiện logic tương tự như mqttCallback nếu cần
        // (Khuyên dùng MQTT để mượt hơn, Server Python sẽ publish vào MQTT)
    }
}

void webSocketEvent(WStype_t type, uint8_t * payload, size_t length) {
    switch(type) {
        case WStype_CONNECTED:
            showMsg("DA KET NOI", "SS NHAN LENH");
            webSocket.sendTXT("ESP_READY_GREETING");
            break;
        case WStype_TEXT:
            handleJson((char*)payload);
            break;
        case WStype_BIN:
            isSpeaking = true;
            isProcessingAudio = true;
            lastSpeakTime = millis();
            size_t bytes_written;
            i2s_write(I2S_NUM_0, payload, length, &bytes_written, 10 / portTICK_PERIOD_MS);
            break;
        case WStype_DISCONNECTED:
            showMsg("MAT KET NOI WS", "THU LAI...");
            break;
    }
}

void setup() {
    Serial.begin(115200);
    pinMode(LED_KHACH, OUTPUT); pinMode(LED_BEP, OUTPUT); pinMode(LED_NGU, OUTPUT);
    
    Wire.begin(OLED_SDA, OLED_SCL);
    display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
    display.setTextColor(WHITE);
    showMsg("WIFI...", "DANG KET NOI");

    WiFi.begin(ssid, password);
    while (WiFi.status() != WL_CONNECTED) delay(500);
    showMsg("WIFI OK", "READY");

    // SETUP MQTT
    mqttClient.setServer(server_ip, mqtt_port);
    mqttClient.setCallback(mqttCallback);

    // SETUP I2S (Giữ nguyên cấu hình của bạn)
    i2s_config_t i2s_config = {
        .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX | I2S_MODE_TX),
        .sample_rate = 16000,
        .bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT,
        .channel_format = I2S_CHANNEL_FMT_ONLY_LEFT,
        .communication_format = I2S_COMM_FORMAT_STAND_I2S,
        .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
        .dma_buf_count = 16,
        .dma_buf_len = 512
    };

    i2s_pin_config_t pin_config = {
        .bck_io_num = MIC_SCK,
        .ws_io_num = MIC_WS,
        .data_out_num = SPK_DIN,
        .data_in_num = MIC_SD
    };

    i2s_driver_install(I2S_NUM_0, &i2s_config, 0, NULL);
    i2s_set_pin(I2S_NUM_0, &pin_config);
    
    pin_config.bck_io_num = SPK_BCLK;
    pin_config.ws_io_num = SPK_LRC;
    i2s_set_pin(I2S_NUM_0, &pin_config);

    webSocket.begin(server_ip, server_port, "/");
    webSocket.onEvent(webSocketEvent);
    webSocket.setReconnectInterval(2000);
}

void loop() {
    webSocket.loop();

    // DUY TRÌ MQTT
    if (!mqttClient.connected()) {
        reconnectMQTT();
    }
    mqttClient.loop();

    // XỬ LÝ LOA (Giữ nguyên logic của bạn)
    if (isSpeaking && (millis() - lastSpeakTime > 1200)) {
        i2s_zero_dma_buffer(I2S_NUM_0); 
        isSpeaking = false;
        isProcessingAudio = false;
        i2s_zero_dma_buffer(I2S_NUM_0);
    }
    
    // GỬI MIC (Giữ nguyên logic của bạn)
    if (webSocket.isConnected() && !isProcessingAudio && !isSpeaking) {
        size_t bytes_read;
        i2s_read(I2S_NUM_0, buffer, BUFFER_SIZE, &bytes_read, 10);
        if (bytes_read > 0) {
            webSocket.sendBIN(buffer, bytes_read);
        }
    }
    delay(1);
}