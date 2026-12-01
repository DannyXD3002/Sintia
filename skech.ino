#include "arduino_secrets.h"
#include <DHT.h>
#include <Nextion.h>
#include "thingProperties.h"
#include <Adafruit_Sensor.h>
#include <HardwareSerial.h>
#include <WiFi.h>
#include <WebServer.h>
#include <cstring>

#ifndef SECRET_SINTIA_LOCAL_TOKEN
#define SECRET_SINTIA_LOCAL_TOKEN ""
#endif

WebServer sintiaServer(80);
bool sintiaServerStarted = false;
bool sintiaTokenWarningPrinted = false;
// Pines PWM
const int pinLuz1 = 12;
const int pinLuz2 = 14;
//Pines de Riego 
const int Zonariego1 = 13;
const int Zonariego2 = 15;
//configura el PWM del ESP32
const int channel1 = 0;
const int channel2 = 1;
const int channel3 = 2;
const int channel4 = 3;  
const int freq = 5000;
const int resolution = 8;
//se usa para comunicacion TX y RX para el ESP32
#define NEXTION_RX 16
#define NEXTION_TX 17
HardwareSerial nextionSerial(2);  //declara el canal para comunicarse al ESP32 en TX y RX
//definicion de pin y tipó de DHT
#define DHTPIN 4
#define DHTTYPE DHT22
//Se asigna el pin y el tipo a una variable .begin para su lectura
DHT dht(DHTPIN, DHTTYPE);
//variables temperatura y humedad
float tem;
float hum;
//Se declara el pin del sensor de humedad de tierra 
int HumPin1 = 34;
int HumPin2 = 35;
//Declara las variables en las que se guarda los datos de los sensores de Humedad de tierra 
int valorHumedad2 = 0;
int valorHumedad1 = 0;

bool sintiaTokenConfigured() {
  return strlen(SECRET_SINTIA_LOCAL_TOKEN) >= 32;
}

bool sintiaRequestAuthorized() {
  if (!sintiaTokenConfigured() || !sintiaServer.hasHeader("Authorization")) {
    return false;
  }
  const String expected = String("Bearer ") + SECRET_SINTIA_LOCAL_TOKEN;
  const String received = sintiaServer.header("Authorization");
  if (received.length() != expected.length()) {
    return false;
  }
  uint8_t difference = 0;
  for (size_t i = 0; i < expected.length(); i++) {
    difference |= static_cast<uint8_t>(expected[i] ^ received[i]);
  }
  return difference == 0;
}

void setZone1(bool enabled) {
  zone1 = enabled;
  digitalWrite(33, enabled ? HIGH : LOW);
  sendToNextion(enabled ? "zona1.txt=\"ON\"" : "zona1.txt=\"OFF\"");
  sendToNextion(enabled ? "z1.txt=\"ON\"" : "z1.txt=\"OFF\"");
}

void setZone2(bool enabled) {
  zone2 = enabled;
  digitalWrite(32, enabled ? HIGH : LOW);
  sendToNextion(enabled ? "zona2.txt=\"ON\"" : "zona2.txt=\"OFF\"");
  sendToNextion(enabled ? "z2.txt=\"ON\"" : "z2.txt=\"OFF\"");
}

void setRiego1(bool enabled) {
  riego1 = enabled;
  digitalWrite(22, enabled ? HIGH : LOW);
  sendToNextion(enabled ? "ri1.txt=\"ON\"" : "ri1.txt=\"OFF\"");
}

void setRiego2(bool enabled) {
  riego2 = enabled;
  digitalWrite(23, enabled ? HIGH : LOW);
  sendToNextion(enabled ? "ri2.txt=\"ON\"" : "ri2.txt=\"OFF\"");
}

void handleSintiaDevices() {
  if (!sintiaRequestAuthorized()) {
    sintiaServer.send(401, "application/json", "{\"error\":\"unauthorized\"}");
    return;
  }
  sintiaServer.send(
    200,
    "application/json",
    "{\"devices\":["
    "{\"id\":\"riego1\",\"name\":\"Riego 1\"},"
    "{\"id\":\"riego2\",\"name\":\"Riego 2\"},"
    "{\"id\":\"zone1\",\"name\":\"Zona 1\"},"
    "{\"id\":\"zone2\",\"name\":\"Zona 2\"}]}"
  );
}

void handleSintiaControl() {
  if (!sintiaRequestAuthorized()) {
    sintiaServer.send(401, "application/json", "{\"error\":\"unauthorized\"}");
    return;
  }
  if (!sintiaServer.hasArg("id") || !sintiaServer.hasArg("state")) {
    sintiaServer.send(400, "application/json", "{\"error\":\"missing id or state\"}");
    return;
  }

  const String device = sintiaServer.arg("id");
  const String state = sintiaServer.arg("state");
  if (state != "on" && state != "off") {
    sintiaServer.send(400, "application/json", "{\"error\":\"state must be on or off\"}");
    return;
  }
  const bool enabled = state == "on";

  if (device == "riego1") {
    setRiego1(enabled);
  } else if (device == "riego2") {
    setRiego2(enabled);
  } else if (device == "zone1") {
    setZone1(enabled);
  } else if (device == "zone2") {
    setZone2(enabled);
  } else {
    sintiaServer.send(404, "application/json", "{\"error\":\"unknown device\"}");
    return;
  }
  sintiaServer.send(200, "application/json", "{\"ok\":true}");
}

void startSintiaServerIfReady() {
  if (sintiaServerStarted || WiFi.status() != WL_CONNECTED) {
    return;
  }
  if (!sintiaTokenConfigured()) {
    if (!sintiaTokenWarningPrinted) {
      Serial.println("Sintia LAN control disabled: define SECRET_SINTIA_LOCAL_TOKEN (32+ characters).");
      sintiaTokenWarningPrinted = true;
    }
    return;
  }
  const char* headers[] = {"Authorization"};
  sintiaServer.collectHeaders(headers, 1);
  sintiaServer.on("/api/sintia/devices", HTTP_GET, handleSintiaDevices);
  sintiaServer.on("/api/sintia/control", HTTP_POST, handleSintiaControl);
  sintiaServer.onNotFound([]() {
    sintiaServer.send(404, "application/json", "{\"error\":\"not found\"}");
  });
  sintiaServer.begin();
  sintiaServerStarted = true;
  Serial.print("Sintia LAN control ready at http://");
  Serial.println(WiFi.localIP());
}

void setup() {
  // Initialize serial and wait for port to open
  Serial.begin(9600);
  nextionSerial.begin(9600, SERIAL_8N1, 16, 17);
  //define los pines para el ESP23
  pinMode(23, OUTPUT);
  pinMode(22, OUTPUT);
  pinMode(12, OUTPUT);
  pinMode(14, OUTPUT);
  pinMode(13, OUTPUT);
  pinMode(15, OUTPUT);
  pinMode(32, OUTPUT);
  pinMode(33, OUTPUT);
  // Defined in thingProperties.h
  initProperties();
  // Connect to Arduino IoT Cloud
  ArduinoCloud.begin(ArduinoIoTPreferredConnection);
  setDebugMessageLevel(2);
  ArduinoCloud.printDebugInfo();
  // configuracion pines PWM, defibe la frecuencia de canal y la resolucion y los designa al pin. 
  ledcSetup(channel1, freq, resolution);
  ledcAttachPin(pinLuz1, channel1);
  ledcSetup(channel2, freq, resolution);
  ledcAttachPin(pinLuz2, channel2);
  ledcSetup(channel3, freq, resolution);
  ledcAttachPin(riego1, channel3);
  ledcSetup(channel4, freq, resolution);
  ledcAttachPin(riego2, channel2);
  dht.begin();
  //enviar mensage a nextion
}

void loop() {
  /*inicia y asocia los valores de los pibes de sensores de humedad de tierra 
  valorHumedad1 = analogRead(HumPin1);
  valorHumedad2 = analogRead(HumPin2);
  float humedadPorc1 = map((valorHumedad1), 0, 2850, 0, 100);
  float humedadPorc2 = map((valorHumedad2), 0, 2850, 0, 100);
  */
  //inicia la busqueda de mensages de nextion a ESP32 y los interpreta
  if (nextionSerial.available()) {
    String message = "";
    while (nextionSerial.available()) {
      message += (char)nextionSerial.read();
      delay(5);
    }
    //de aqui para abajo comienza el coidigo
    //Zonas Luz
    if (message.indexOf("prender1") != -1) {
      setZone1(digitalRead(33) != HIGH);
    }
    if (message.indexOf("prender2") != -1) {
      setZone2(digitalRead(32) != HIGH);
    }
    //manda mensage de ON / OFF al nextion
    if (digitalRead(33) == 1) {
      sendToNextion("z1.txt=\"ON\"");
    } else {
      sendToNextion("z1.txt=\"OFF\"");
    }
    if (digitalRead(32) == 1) {
      sendToNextion("z2.txt=\"ON\"");
    } else {
      sendToNextion("z2.txt=\"OFF\"");
    }
    //Riego
    if (message.indexOf("riego1") != -1) {
      setRiego1(digitalRead(22) != HIGH);
    }
    if (message.indexOf("riego2") != -1) {
      setRiego2(digitalRead(23) != HIGH);
    }
    //envia ON/OFF al nextion de la zona riego
    if (message.indexOf("Riegototal") != -1) {
      setRiego1(digitalRead(22) != HIGH);
      setRiego2(digitalRead(23) != HIGH);
    }
    if (digitalRead(22) == HIGH) {
      sendToNextion("ri1.txt=\"ON\"");
    } else {
      sendToNextion("ri1.txt=\"OFF\"");
    }
    if (digitalRead(23) == HIGH) {
      sendToNextion("ri2.txt=\"ON\"");
    } else {
      sendToNextion("ri2.txt=\"OFF\"");
    }
    //valor pin pwm
    if (message.indexOf("A") != -1) {
      ledcWrite(channel2, 50);
    }
    if (message.indexOf("B") != -1) {
      ledcWrite(channel2, 100);
    }
    if (message.indexOf("C") != -1) {
      ledcWrite(channel2, 125);
    }
    if (message.indexOf("D") != -1) {
      ledcWrite(channel2, 255);
    }
    if (message.indexOf("E") != -1) {
      ledcWrite(channel1, 50);
    }
    if (message.indexOf("F") != -1) {
      ledcWrite(channel1, 100);
    }
    if (message.indexOf("G") != -1) {
      ledcWrite(channel1, 125);
    }
    if (message.indexOf("H") != -1) {
      ledcWrite(channel1, 255);
    }
    sendToNextion("temp.txt=\"" + String(tem) + "\"");  //envia los valores del Temp y Hum al nextion
    sendToNextion("hum.txt=\"" + String(hum) + "\"");
    /*
    sendToNextion("humsuelo1.txt=\"" + String(humedadPorc1) + "\"");//envia los valores humedad de suelo 1 y 2 al nextion
    sendToNextion("humsuelo2.txt=\"" + String(humedadPorc2) + "\"");
    */
  }

  //vincula "hum" y "tem" para usar float declarado al inicio y resivir e interactuar con los valores del DHT22
  hum = dht.readHumidity();
  tem = dht.readTemperature();
  humedadPorc1 = dht.readHumidity();
  ArduinoCloud.update();
  startSintiaServerIfReady();
  if (sintiaServerStarted) {
    sintiaServer.handleClient();
  }

  if (ArduinoCloud.connected()) {
    sendToNextion("online.txt=\"ONLINE\"");
  } else {
    sendToNextion("online.txt=\"OFFLINE\"");
  }
  
}
void onZone1Change() {
  setZone1(zone1);
}
void onZone2Change() {
  setZone2(zone2);
}
void onHumedadChange() {
  //No se usa, lo dio arduino cloud por defecto pero no se usa :v
}
void onTempChange() {
  //tampoco se usa :D
}
void onRiego1Change() {
  setRiego1(riego1);
}
void onRiego2Change() {
  setRiego2(riego2);
}
//envia y finaliza los comandos que se envian/resiven del nextion
void updateWaveform(int value, int channel) {
  String command = "add 9," + String(channel) + "," + String(value);
  sendToNextion(command);
}
void sendToNextion(String command) {
  nextionSerial.print(command);
  nextionSerial.write(0xFF);
  nextionSerial.write(0xFF);
  nextionSerial.write(0xFF);
}

String readNextionData() {
  String data = "";
  while (nextionSerial.available()) {
    char c = nextionSerial.read();
    data += c;
    if (data.endsWith("\xFF\xFF\xFF")) {  // Final de comando de Nextion
      break;
    }
  }
}

/*
  Since HumedadPorc1 is READ_WRITE variable, onHumedadPorc1Change() is
  executed every time a new value is received from IoT Cloud.
*/
void onHumedadPorc1Change()  {
  // Add your code here to act upon HumedadPorc1 change
}