#!/usr/bin/env python3
"""Fabrique pipistrelle/donnees/catalogue-cartes.toml : familles, modèles et mots-clés des cartes suivies.

Chaque modèle reçoit ses mots-clés à partir de son nom (variantes tiret / espace, « + » / « plus »,
« 2W » / « 2 W », marque collée), plus ceux donnés à la main après « | ». Le classement de Pipistrelle
prend le mot-clé le plus long trouvé dans le titre : un nom plus précis (« ODROID-H4+ ») l'emporte sur
le nom court (« ODROID-H4 »). Codes déjà en place (PI5, CM4, OPI5, ROCK5…) gardés : les fiches suivent.

    python3 scripts/catalogue-cartes.py > pipistrelle/donnees/catalogue-cartes.toml
"""
import re
import sys

# famille : (clé, nom, couleur, préfixe de code, marque à ajouter devant les mots-clés, modèles)
# modèle : "CODE=Nom affiché|mot-clé|mot-clé" ; CODE facultatif ; « ! » devant un mot-clé = pris tel quel
F = []


def fam(cle, nom, couleur, prefixe, marques, modeles):
    F.append((cle, nom, couleur, prefixe, marques, modeles))


fam("rpi", "Raspberry Pi", "#c51a4a", "PI", [], [
    "PI5=Pi 5|raspberry pi 5",
    "PI4=Pi 4 Model B|raspberry pi 4|raspberry pi 4 model b|raspberry pi 4b",
    "PI3BP=Pi 3 Model B+|raspberry pi 3 model b+|raspberry pi 3b+|raspberry pi 3 b+",
    "PI3AP=Pi 3 Model A+|raspberry pi 3 model a+|raspberry pi 3a+|raspberry pi 3 a+",
    "PI3=Pi 3 Model B|raspberry pi 3|raspberry pi 3 model b|raspberry pi 3b",
    "PI2=Pi 2 Model B|raspberry pi 2|raspberry pi 2 model b",
    "PI1BP=Pi 1 Model B+|raspberry pi 1 model b+|raspberry pi model b+|raspberry pi 1 b+",
    "PIZERO=Pi Zero|pi zero|raspberry pi zero|raspberry pi zero v1.3",
    "PIZEROW=Pi Zero W|pi zero w|raspberry pi zero w",
    "PIZEROWH=Pi Zero WH|pi zero wh|raspberry pi zero wh",
    "PIZERO2=Pi Zero 2 W|pi zero 2|raspberry pi zero 2 w|pi zero 2w|pi zero 2 wh|raspberry pi zero 2|raspberry pi zero 2w|raspberry pi zero 2 wh",
    "PI400=Pi 400|raspberry pi 400",
    "PI500=Pi 500|raspberry pi 500",
    "PI500P=Pi 500+|raspberry pi 500+|raspberry pi 500 plus",
    "CM1=Compute Module 1|compute module 1|raspberry pi cm1",
    "CM3=Compute Module 3|compute module 3|raspberry pi cm3",
    "CM3P=Compute Module 3+|compute module 3+|compute module 3 plus|raspberry pi cm3+",
    "CM4=Compute Module 4|cm4|compute module 4",
    "CM4S=Compute Module 4S|compute module 4s|cm4s",
    "CM5=Compute Module 5|cm5|compute module 5",
    "PICO=Pico|raspberry pi pico",
    "PICOH=Pico H|raspberry pi pico h",
    "PICOW=Pico W|raspberry pi pico w",
    "PICOWH=Pico WH|raspberry pi pico wh",
    "PICO2=Pico 2|raspberry pi pico 2",
    "PICO2W=Pico 2 W|raspberry pi pico 2 w|raspberry pi pico 2w",
])
fam("opi", "Orange Pi", "#f08a00", "OPI", ["orange pi", "orangepi"], [
    "OPI5=Orange Pi 5", "Orange Pi 5B", "Orange Pi 5 Plus", "Orange Pi 5 Pro", "Orange Pi 5 Max", "Orange Pi 5 Ultra",
    "Orange Pi 4", "Orange Pi 4B", "Orange Pi 4 LTS", "Orange Pi 3", "Orange Pi 3 LTS", "Orange Pi 3B",
    "Orange Pi 3G-IoT-A", "Orange Pi 2G-IoT", "Orange Pi Zero", "Orange Pi Zero LTS", "Orange Pi Zero 2",
    "Orange Pi Zero 2W", "OPIZ3=Orange Pi Zero 3", "Orange Pi Zero 3W", "Orange Pi One", "Orange Pi One Plus",
    "Orange Pi PC", "Orange Pi PC Plus", "Orange Pi PC 2", "Orange Pi Plus 2E", "Orange Pi Win", "Orange Pi Win Plus",
    "Orange Pi RK3399", "Orange Pi RK3588S", "Orange Pi AIpro", "Orange Pi AIpro 20T", "Orange Pi RV", "Orange Pi RV2",
    "Orange Pi CM4", "Orange Pi CM5", "Orange Pi R1", "Orange Pi R1 Plus", "Orange Pi R1 Plus LTS", "Orange Pi R2S",
    "Orange Pi R2 Pro", "Orange Pi R2S Plus",
])
fam("bpi", "Banana Pi", "#e8c31c", "BPI", ["banana pi", "bananapi"], [
    "BPI-M1", "BPI-M1+", "BPI-M2", "BPI-M2+", "BPI-M2 Zero", "BPI-M2 Berry", "BPI-M2 Ultra", "BPI-M2 Magic",
    "BPI-M2S", "BPI-M3", "BPI-M4", "BPI-M4 Berry", "BPI-M4 Zero", "BPI-M5", "BPI-M6", "BPI-M7", "BPI-M7S", "BPI-M8",
    "BPI-M64", "BPI-R2", "BPI-R2 Pro", "BPI-R3", "BPI-R3 Mini", "BPI-R4", "BPI-R4 Pro", "BPI-R4 Lite", "BPI-R64",
    "BPI-RV2", "BPI-P2 Zero", "BPI-P2 Pro", "BPI-F2S", "BPI-F4", "BPI-Forge1", "BPI-CM4", "BPI-CM5 Pro", "BPI-CM6",
    "BPI-AI2N", "BPI-SM9", "BPI-SM10", "BPI-CanMV-K230D-Zero|canmv-k230d zero|k230d zero",
])
fam("rad", "Radxa", "#2f6fe0", "RX", ["radxa"], [
    "ROCK 2A|rock 2a", "ROCK 2F|rock 2f", "ROCK 3A|rock 3a", "ROCK 3B|rock 3b", "ROCK 3C|rock 3c", "ROCK 4A|rock 4a",
    "ROCK 4A+|rock 4a+|rock 4a plus", "ROCK 4B|rock 4b", "ROCK 4B+|rock 4b+|rock 4b plus", "ROCK 4C+|rock 4c+|rock 4c plus",
    "ROCK 4D|rock 4d", "ROCK 4SE|rock 4se|rock 4 se", "ROCK 5A|rock 5a|rock5a", "ROCK5=ROCK 5B|rock 5b|rock 5 b|rock5b",
    "ROCK 5B+|rock 5b+|rock 5b plus|rock5b+", "ROCK 5C|rock 5c|rock5c", "ROCK 5T|rock 5t", "ROCK 5 ITX|rock 5 itx",
    "ROCK 5 ITX+|rock 5 itx+|rock 5 itx plus", "ZERO", "ZERO 2 Pro", "ZERO 3W", "ZERO 3E",
    "ROCK Pi 4|rock pi 4|rockpi 4", "ROCK Pi 4A|rock pi 4a|rockpi 4a", "ROCK Pi 4B|rock pi 4b|rockpi 4b",
    "ROCK Pi 4C|rock pi 4c|rockpi 4c", "ROCK Pi E|rock pi e|rockpi e", "ROCK Pi S|rock pi s|rockpi s",
    "ROCK Pi S0|rock pi s0|rockpi s0", "Cubie A5E|cubie a5e", "Cubie A7A|cubie a7a", "Cubie A7S|cubie a7s",
    "Cubie A7Z|cubie a7z", "Dragon Q6A|dragon q6a", "Dragon Q8B|dragon q8b", "Orion O6|orion o6", "Orion O6N|orion o6n",
    "NIO 12L|nio 12l", "X2L", "X4", "SiRider S1|sirider s1", "CM3", "CM5",
])
fam("odr", "ODROID", "#0f7c6c", "OD", ["odroid"], [
    "ODROID-C0", "ODROID-C1", "ODROID-C2", "ODROID-C4", "ODROID-C5", "ODROID-CN1", "ODROID-N2", "ODROID-N2+",
    "ODROID-N2L", "ODROID-M1", "ODROID-M1S", "ODROID-M2", "ODROID-H2", "ODROID-H2+", "ODROID-H3", "ODROID-H3+",
    "ODROID-H4", "ODROID-H4+", "ODROID-H4 Ultra", "ODROID-H5", "ODROID-XU3", "ODROID-XU3 Lite", "ODROID-XU4",
    "ODROID-XU4Q", "ODROID-HC1", "ODROID-HC2", "ODROID-HC4", "ODROID-MC1", "ODROID-GO", "ODROID-GO Advance",
    "ODROID-GO Super", "ODROID-GO Ultra", "ODROID-GO Ultra+",
])
fam("jet", "NVIDIA Jetson", "#5f9400", "JT", [], [
    "Nano Developer Kit|jetson nano developer kit|jetson nano dev kit|jetson nano devkit|jetson nano b01",
    "Nano Module|jetson nano module|jetson nano 16gb emmc|jetson nano production module",
    "TX1|jetson tx1", "TX2|jetson tx2", "TX2i|jetson tx2i", "TX2 NX|jetson tx2 nx",
    "Xavier NX|jetson xavier nx|xavier nx", "AGX Xavier|jetson agx xavier|agx xavier",
    "AGX Xavier Industrial|agx xavier industrial",
    "Orin Nano 4GB|orin nano 4gb|orin nano 4 gb", "Orin Nano 8GB|orin nano 8gb|orin nano 8 gb",
    "ORIN=Orin Nano Super Developer Kit|orin nano|orin nano super|orin nano developer kit|orin nano dev kit|orin nano devkit",
    "Orin NX 8GB|orin nx 8gb|orin nx 8 gb", "Orin NX 16GB|orin nx 16gb|orin nx 16 gb",
    "AGX Orin 32GB|agx orin 32gb|agx orin 32 gb",
    "AGX Orin 64GB|agx orin 64gb|agx orin 64 gb|agx orin developer kit|agx orin dev kit",
    "AGX Orin Industrial|agx orin industrial", "T4000|jetson t4000", "T5000|jetson t5000",
    "AGX Thor Developer Kit|agx thor|jetson agx thor developer kit|agx thor dev kit",
])
fam("lpd", "LattePanda", "#e5007f", "LP", ["lattepanda"], [
    "LattePanda V1|lattepanda v1|lattepanda 4g/64gb|lattepanda 2g/32gb", "LattePanda Alpha", "LattePanda Delta",
    "LattePanda 3 Delta|lattepanda 3 delta|lattepanda delta 3|lattepanda delta 3.0", "LattePanda Mu", "LattePanda Sigma",
    "LattePanda IOTA",
])
fam("ffl", "Firefly", "#ff6a00", "FF", ["firefly"], [
    "ROC-RK3328-CC", "ROC-RK3399-PC", "ROC-RK3399-PC-PLUS", "ROC-RK3566-PC", "ROC-RK3568-PC", "ROC-RK3588S-PC",
    "ROC-RK3588-PC", "ROC-RK3588S-CC", "Core-3566", "Core-3568J", "Core-3588J", "AIO-3568J", "AIO-3588J",
    "AIO-3399J", "ITX-3588J", "EC-R3588SPC", "Station P2|station p2", "Station M3|station m3",
])
fam("lib", "Libre Computer", "#3f51b5", "LC", ["libre computer"], [
    "Le Potato (AML-S905X-CC)|le potato|aml-s905x-cc",
    "Sweet Potato (AML-S905X-CC-V2)|sweet potato|aml-s905x-cc-v2",
    "Renegade (ROC-RK3328-CC)|libre computer renegade|renegade roc-rk3328-cc",
    "Renegade Elite (ROC-RK3399-PC)|renegade elite|libre computer renegade elite",
    "Tritium (ALL-H3-CC / ALL-H5-CC)|libre computer tritium|tritium all-h3-cc|tritium all-h5-cc|all-h3-cc|all-h5-cc",
    "Solitude (AML-S905D3-CC)|libre computer solitude|aml-s905d3-cc",
    "Alta (AML-A311D-CC)|libre computer alta|aml-a311d-cc",
])
fam("zim", "ZimaBoard", "#4a6cf7", "ZB", [], [
    "ZimaBoard|zimaboard|zimaboard 832|zimaboard 432|zimaboard 216", "ZimaBoard 2|zimaboard 2|zimaboard2",
    "ZimaBlade|zimablade",
])
fam("tnk", "ASUS Tinker Board", "#0b2a63", "TB", [], [
    "Tinker Board|tinker board", "Tinker Board S|tinker board s", "Tinker Board 2|tinker board 2",
    "Tinker Board 2S|tinker board 2s", "Tinker Board 3|tinker board 3", "Tinker Board 3S|tinker board 3s",
    "Tinker Board R2.0|tinker board r2.0", "Tinker Board R2.1|tinker board r2.1",
    "Tinker Board Industrial|tinker board industrial",
])
fam("udo", "UDOO", "#e63c2f", "UD", ["udoo"], [
    "UDOO Neo", "UDOO Neo Basic", "UDOO Neo Extended", "UDOO Quad", "UDOO Dual", "UDOO Bolt", "UDOO Bolt Gear",
    "UDOO Bolt V3", "UDOO Bolt V8", "UDOO X86", "UDOO X86 Ultra", "UDOO X86 II", "UDOO X86 II Advanced Plus",
])
fam("npi", "FriendlyELEC (NanoPi)", "#00a2e8", "NP", ["friendlyelec"], [
    "NanoPi NEO", "NanoPi NEO2", "NanoPi NEO3", "NanoPi NEO Air", "NanoPi NEO Core", "NanoPi NEO Core2",
    "NanoPi NEO Plus2", "NanoPi M1", "NanoPi M2", "NanoPi M4", "NanoPi M4V2", "NanoPi M4B", "NanoPi R1", "NanoPi R2S",
    "NanoPi R2C", "NanoPi R3S", "NanoPi R4S", "NanoPi R5S", "NanoPi R6S", "NanoPi R6C", "NanoPi R6S Plus",
    "NanoPi R76S", "NanoPi T2", "NanoPi T3", "NanoPi T4", "NanoPi T6", "NanoPi K1 Plus", "NanoPi K2", "NanoPi Fire3",
    "NanoPC-T4", "NanoPC-T6", "NanoPC-T6 LTS",
    # relevés sur la boutique FriendlyELEC le 11/12/2026
    "NanoPi M5", "NanoPi M6", "NanoPi R5C", "NanoPi R28S", "NanoPi R1S", "NanoPi Duo2", "NanoPi Zero2", "ZeroPi",
])
fam("kha", "Khadas", "#111111", "KH", ["khadas"], [
    # noms courts : la boutique Khadas ne répète pas sa marque (« VIM4 », « Edge2 »)
    "Khadas VIM1|khadas vim1|vim1", "Khadas VIM1S|khadas vim1s|vim1s", "Khadas VIM2|khadas vim2|vim2",
    "Khadas VIM3|khadas vim3|vim3", "Khadas VIM3L|khadas vim3l|vim3l", "Khadas VIM4|khadas vim4|vim4", "Khadas Edge",
    "Khadas Edge-V", "Khadas Edge2|khadas edge2|edge2", "Khadas Mind", "Khadas Mind 2", "Khadas Mind Graphics",
])
fam("pin", "Pine64", "#2c8c99", "PN", ["pine64"], [
    "Pine A64|pine a64|pine64 a64", "Pine A64+|pine a64+|pine a64 plus", "Pine H64|pine h64",
    "Pine H64 Model B|pine h64 model b|pine h64-b", "Rock64|rock64", "RockPro64|rockpro64",
    "Quartz64 Model A|quartz64 model a|quartz64-a", "Quartz64 Model B|quartz64 model b|quartz64-b",
    "Quartz64 Zero|quartz64 zero", "Ox64|ox64", "Star64|star64", "PineTab|pinetab", "PinePhone|pinephone",
    "PinePhone Pro|pinephone pro",
])
fam("bbb", "BeagleBoard", "#d35400", "BB", [], [
    "BeagleBone Black|beaglebone black", "BeagleBone Black Wireless|beaglebone black wireless",
    "BeagleBone AI|beaglebone ai", "BeagleBone AI-64|beaglebone ai-64|beaglebone ai 64",
    "BeagleBone Green|beaglebone green", "BeagleBone Green Wireless|beaglebone green wireless",
    "BeagleBone Blue|beaglebone blue", "BeaglePlay|beagleplay", "BeagleV-Ahead|beaglev-ahead|beaglev ahead",
    "BeagleV-Fire|beaglev-fire|beaglev fire", "BeagleY-AI|beagley-ai|beagley ai", "PocketBeagle|pocketbeagle",
    "PocketBeagle 2|pocketbeagle 2",
])
fam("mlv", "Milk-V", "#7a3cff", "MV", [], [
    "Duo|milk-v duo|milkv duo|milk v duo", "Duo 256M|milk-v duo 256m|milkv duo 256m|duo 256m",
    "Duo S|milk-v duo s|milkv duo s", "Duo Module 01|milk-v duo module 01|duo module 01",
    "Mars|milk-v mars|milkv mars", "Mars CM|milk-v mars cm|milkv mars cm", "Jupiter|milk-v jupiter|milkv jupiter",
    "Meles|milk-v meles|milkv meles", "Megrez|milk-v megrez|milkv megrez", "Pioneer|milk-v pioneer|milkv pioneer",
    "Oasis|milk-v oasis|milkv oasis",
])
fam("sfv", "StarFive", "#1d4ed8", "SF", ["starfive"], [
    "VisionFive|visionfive", "VisionFive 2|visionfive 2|visionfive2", "VisionFive 2 Lite|visionfive 2 lite",
    "VisionFive 2 V1.3B|visionfive 2 v1.3b", "VisionFive 2 V1.3B Lite|visionfive 2 v1.3b lite",
    "JH7110 Development Board|jh7110 development board|starfive jh7110",
])
fam("lfx", "Luckfox", "#ff7f27", "LF", ["luckfox"], [
    "Luckfox Pico", "Luckfox Pico Plus", "Luckfox Pico Max", "Luckfox Pico Mini", "Luckfox Pico Mini B",
    "Luckfox Pico Pro", "Luckfox Pico Ultra", "Luckfox Lyra", "Luckfox Omni3576",
])
fam("yyt", "Youyeetoo", "#d81b60", "YY", ["youyeetoo"], [
    "Youyeetoo X1", "Youyeetoo X1S", "Youyeetoo X2", "Youyeetoo X3", "Youyeetoo X4", "Youyeetoo R1", "Youyeetoo R2",
    "Youyeetoo RK3588", "Youyeetoo RK3566", "Youyeetoo CM4",
])
fam("arm", "ArmSoM", "#00897b", "AS", ["armsom"], [
    "ArmSoM Sige1|sige1", "ArmSoM Sige3|sige3", "ArmSoM Sige5|sige5", "ArmSoM Sige7|sige7", "ArmSoM CM5",
    # noms courts de la boutique ArmSoM (11/12/2026) ; « CM5 » seul reste au Raspberry Pi : la source ArmSoM est
    # limitée à sa famille
    "ArmSoM AIM7|armsom aim7|aim7", "ArmSoM AIM5|armsom aim5|aim5", "ArmSoM Sige6|sige6", "ArmSoM Sige7s|sige7s",
    "ArmSoM CM7s|armsom cm7s|cm7s",
])
fam("olx", "Olimex", "#2e7d32", "OX", ["olimex"], [
    "OLinuXino A10|a10-olinuxino|olinuxino a10", "OLinuXino A20|a20-olinuxino|olinuxino a20",
    "OLinuXino A64|a64-olinuxino|olinuxino a64", "OLinuXino Lime|olinuxino-lime|olinuxino lime",
    "OLinuXino Lime2|olinuxino-lime2|olinuxino lime2", "OLinuXino Micro|olinuxino-micro|olinuxino micro",
    "OLinuXino Maxi|olinuxino-maxi|olinuxino maxi", "OLinuXino iMX233|imx233-olinuxino|olinuxino imx233",
    "ESP32-PoE|esp32-poe|esp32 poe", "ESP32-POE-ISO|esp32-poe-iso|esp32 poe iso",
    "ESP32-DevKit-LiPo|esp32-devkit-lipo|esp32 devkit lipo",
])
fam("sip", "Sipeed (Lichee, Maix)", "#e53935", "SP", ["sipeed"], [
    "Lichee Pi Zero|lichee pi zero|licheepi zero", "Lichee Pi 4A|lichee pi 4a|licheepi 4a",
    "Lichee Pi 3A|lichee pi 3a|licheepi 3a", "Lichee Pi 3B|lichee pi 3b|licheepi 3b", "Lichee RV|lichee rv",
    "Lichee RV Nano|lichee rv nano|licheerv nano", "Lichee Console 4A|lichee console 4a",
    "Lichee Cluster 4A|lichee cluster 4a", "Maix Bit|maix bit", "Maixduino|maixduino", "MaixCAM|maixcam",
    "MaixCAM Pro|maixcam pro",
])
fam("mgp", "MangoPi", "#ff9800", "MG", [], [
    "MQ-Pro|mangopi mq-pro|mango pi mq-pro|mq-pro", "MQ-Quad|mangopi mq-quad|mango pi mq-quad|mq-quad",
    "MQ-Quad Plus|mangopi mq-quad plus|mq-quad plus", "MQ-Dual|mangopi mq-dual|mq-dual",
    "MQ-R|mangopi mq-r|mango pi mq-r", "MQ-R-T113|mangopi mq-r-t113|mq-r-t113", "MQ-RV|mangopi mq-rv|mq-rv",
])
fam("cpi", "Cool Pi", "#00bcd4", "CP", [], [
    "Cool Pi 4|cool pi 4|coolpi 4", "Cool Pi 4 Model B (4B)|cool pi 4b|cool pi 4 model b|coolpi 4b",
    "Cool Pi CM5|cool pi cm5|coolpi cm5", "Cool Pi CM5 EVB|cool pi cm5 evb|coolpi cm5 evb",
    "Cool Pi Armbian|cool pi armbian",
])
fam("mek", "Mekotronics", "#546e7a", "MK", ["mekotronics"], [
    "Mekotronics R58", "Mekotronics R58X", "Mekotronics R58 Mini", "Mekotronics R58 Max", "Mekotronics R58X-4G",
    "Mekotronics RK3588", "Mekotronics RK3568",
])
fam("wsh", "Waveshare", "#1565c0", "WS", ["waveshare"], [
    "CM4-NANO|cm4-nano", "CM4-IO-BASE|cm4-io-base", "CM4-IO-BASE-B|cm4-io-base-b", "CM5-IO-BASE|cm5-io-base",
    "RP2040-PiZero|rp2040-pizero", "ESP32-S3-Touch-LCD|esp32-s3-touch-lcd", "RP2040-Zero|rp2040-zero",
    "RP2040-Tiny|rp2040-tiny", "RP2040-One|rp2040-one", "ESP32-S3-Zero|esp32-s3-zero",
])
fam("dfr", "DFRobot", "#f39c12", "DF", ["dfrobot"], [
    "FireBeetle 2 ESP32|firebeetle 2 esp32|firebeetle esp32", "FireBeetle 2 ESP32-S3|firebeetle 2 esp32-s3",
    "FireBeetle 2 ESP32-C6|firebeetle 2 esp32-c6", "UNIHIKER|unihiker", "UNIHIKER M10|unihiker m10",
    "UNIHIKER K10|unihiker k10", "Beetle ESP32|beetle esp32", "Beetle RP2040|beetle rp2040", "Romeo ESP32|romeo esp32",
])
fam("ard", "Arduino", "#00878f", "AR", ["arduino"], [
    "Uno R3|arduino uno r3|uno r3|arduino uno rev3|uno rev3", "UNOR4=Uno R4|uno r4", "Uno R4 Minima|uno r4 minima", "Uno R4 WiFi|uno r4 wifi",
    "UNOQ=Uno Q|uno q", "MEGA=Mega 2560|mega 2560", "Leonardo|arduino leonardo", "Micro|arduino micro",
    "Nano|arduino nano", "Nano Every|arduino nano every|nano every", "Nano 33 IoT|arduino nano 33 iot|nano 33 iot",
    "Nano 33 BLE|arduino nano 33 ble|nano 33 ble", "Nano 33 BLE Sense|arduino nano 33 ble sense|nano 33 ble sense",
    "NANOESP=Nano ESP32|nano esp32|arduino nano esp32",
    "GIGA R1 WiFi|giga r1", "Portenta H7|portenta h7", "Portenta X8|portenta x8", "Portenta C33|portenta c33",
    "Portenta Machine Control|portenta machine control", "Opta|arduino opta", "Nicla Vision|nicla vision",
    "Nicla Sense ME|nicla sense me", "Nicla Voice|nicla voice", "MKR Zero|mkr zero", "MKR WiFi 1010|mkr wifi 1010",
    "MKR WAN 1310|mkr wan 1310", "Yún|arduino yún|arduino yun", "Due|arduino due",
])
fam("esp", "ESP32", "#d9452b", "ES", ["espressif"], [
    "ESP32 DevKit V1|esp32 devkit v1|esp32-devkit-v1", "ESP32-WROOM-32|esp32-wroom-32|esp-wroom-32",
    "ESP32-WROVER|esp32-wrover", "ESP32-S2|esp32-s2", "S3=ESP32-S3|esp32-s3|esp32s3", "ESP32-C2|esp32-c2",
    "ESP32-C3|esp32-c3|esp32c3", "ESP32-C5|esp32-c5", "C6=ESP32-C6|esp32-c6|esp32c6", "ESP32-H2|esp32-h2", "ESP32-P4|esp32-p4",
    "ESP32-P4 Function EV Board|esp32-p4-function-ev-board|esp32-p4 function ev",
    "ESP32-S3-BOX|esp32-s3-box", "ESP32-S3-BOX-3|esp32-s3-box-3", "ESP32-LyraT|esp32-lyrat",
    "ESP32-Korvo|esp32-korvo",
])
fam("m5s", "M5Stack", "#ff5722", "M5", ["m5stack"], [
    "Basic|m5stack basic", "Gray|m5stack gray|m5stack grey", "Core2|m5stack core2|m5core2",
    "CoreS3|m5stack cores3|m5cores3", "CoreS3 SE|m5stack cores3 se|cores3 se", "CoreInk|m5stack coreink|coreink",
    "CoreMP135|coremp135", "Atom Lite|atom lite|atomlite", "Atom Matrix|atom matrix", "AtomS3|atoms3|atom s3|atoms3 lite|atom s3 lite",
    "AtomS3R|atoms3r|atom s3r", "Stamp Pico|stamp pico|m5stamp pico", "Stamp S3|stamp s3|m5stamps3|m5stamp s3",
    "Cardputer|cardputer", "Paper|m5paper|m5stack paper", "Dial|m5dial|m5stack dial", "Tough|m5stack tough",
])
fam("see", "Seeed Studio", "#8bc34a", "SE", ["seeed studio", "seeed"], [
    "ODYSSEY X86J4105|odyssey x86j4105|odyssey-x86j4105", "ODYSSEY X86J4125|odyssey x86j4125|odyssey-x86j4125",
    "ODYSSEY X86J4125 V2|odyssey x86j4125 v2|odyssey-x86j4125 v2",
    "reComputer J1010|recomputer j1010", "reComputer J1020|recomputer j1020", "reComputer J2011|recomputer j2011",
    "reComputer J2021|recomputer j2021", "reComputer J4011|recomputer j4011", "reComputer J4012|recomputer j4012",
    "reComputer Industrial|recomputer industrial", "reComputer RK3588|recomputer rk3588",
    "reComputer RK3576|recomputer rk3576",
    "XIAO SAMD21|xiao samd21", "XIAO RP2040|xiao rp2040", "XIAO nRF52840|xiao nrf52840", "XIAO ESP32C3|xiao esp32c3|xiao esp32-c3",
    "XIAO ESP32S3|xiao esp32s3|xiao esp32-s3", "XIAO ESP32S3 Sense|xiao esp32s3 sense|xiao esp32-s3 sense",
    "XIAO ESP32C6|xiao esp32c6|xiao esp32-c6", "XIAO RP2350|xiao rp2350", "XIAO nRF54L15|xiao nrf54l15",
    "Wio Terminal|wio terminal", "Wio Lite|wio lite", "Wio-E5|wio-e5", "Wio Tracker|wio tracker",
    "Grove AI HAT|grove ai hat", "Grove Vision AI|grove vision ai", "SenseCAP|sensecap",
])
fam("ecw", "Elecrow", "#2196f3", "EC", ["elecrow"], [
    "CrowPi|crowpi", "CrowPi2|crowpi2|crowpi 2", "CrowPi L|crowpi l", "CrowPi3|crowpi3|crowpi 3",
    "CrowPi Raspberry Pi Kit|crowpi raspberry pi kit", "CrowPanel ESP32|crowpanel esp32|crowpanel",
    "CrowPanel Advance|crowpanel advance", "CrowPanel Pico|crowpanel pico", "Crowduino|crowduino",
    "Crowtail|crowtail", "CrowBot|crowbot",
])
fam("ada", "Adafruit", "#000000", "AF", ["adafruit"], [
    "Feather RP2040|feather rp2040", "Feather ESP32-S3|feather esp32-s3", "Feather M4 Express|feather m4 express",
    "Feather nRF52840|feather nrf52840", "Metro M4|metro m4", "Metro RP2040|metro rp2040",
    "Circuit Playground Express|circuit playground express", "Circuit Playground Bluefruit|circuit playground bluefruit",
    "QT Py RP2040|qt py rp2040", "QT Py ESP32-S3|qt py esp32-s3", "ItsyBitsy RP2040|itsybitsy rp2040",
    "ItsyBitsy M4|itsybitsy m4", "Trinket M0|trinket m0", "Grand Central M4|grand central m4",
    "Matrix Portal|matrix portal|matrixportal", "PyPortal|pyportal", "CLUE|adafruit clue",
])
fam("spf", "SparkFun", "#e0311c", "SK", ["sparkfun"], [
    "RedBoard|sparkfun redboard", "RedBoard Artemis|redboard artemis", "Thing Plus ESP32|thing plus esp32",
    "Thing Plus RP2040|thing plus rp2040", "Pro Micro RP2040|pro micro rp2040", "MicroMod|sparkfun micromod",
    "RTK Surveyor|rtk surveyor", "Edge|sparkfun edge", "Qwiic Micro|qwiic micro", "IoT RedBoard|iot redboard",
])
fam("upb", "UP Board (AAEON)", "#1a237e", "UP", ["aaeon"], [
    "UP Board|up board|aaeon up board", "UP Board 2|up board 2", "UP Squared|up squared|up²",
    "UP Squared V2|up squared v2", "UP Squared Pro|up squared pro", "UP Squared 6000|up squared 6000",
    "UP Xtreme|up xtreme", "UP Xtreme i11|up xtreme i11", "UP Xtreme i14|up xtreme i14", "UP Core|up core",
    "UP Core Plus|up core plus", "UP 4000|up 4000", "UP 7000|up 7000",
])
fam("aae", "AAEON industriel", "#37474f", "AE", ["aaeon"], [
    "PICO-TGU4|pico-tgu4", "PICO-ADN4|pico-adn4", "BOXER-8640AI|boxer-8640ai", "BOXER-8651AI|boxer-8651ai",
    "BOXER-8652AI|boxer-8652ai", "BOXER-8653AI|boxer-8653ai",
])
# cartes porteuses : « carrier » fait partie du mot-clé, pour qu'un mot d'exclusion « carrier » ne les écarte pas
fam("auv", "Auvidea", "#455a64", "AV", ["auvidea"], [
    "JNX30|jnx30|jnx30 carrier", "JNX30D|jnx30d|jnx30d carrier", "JNX40|jnx40|jnx40 carrier", "JNX42|jnx42|jnx42 carrier", "JNX45|jnx45|jnx45 carrier", "JNX46|jnx46|jnx46 carrier", "JNX47|jnx47|jnx47 carrier",
    "JNX48|jnx48|jnx48 carrier", "JNX55|jnx55|jnx55 carrier", "JNX60|jnx60|jnx60 carrier", "JNX65|jnx65|jnx65 carrier", "JNX75|jnx75|jnx75 carrier",
])
fam("tdx", "Toradex", "#0277bd", "TX", ["toradex"], [
    "Verdin iMX8M Mini|verdin imx8m mini|verdin imx8m-mini|verdin i.mx 8m mini",
    "Verdin iMX8M Plus|verdin imx8m plus|verdin imx8m-plus|verdin i.mx 8m plus", "Verdin AM62|verdin am62",
    "Verdin AM62P|verdin am62p", "Apalis iMX8|apalis imx8|apalis i.mx 8", "Apalis iMX8X|apalis imx8x|apalis i.mx 8x",
    "Colibri iMX7|colibri imx7|colibri i.mx 7", "Colibri iMX8X|colibri imx8x|colibri i.mx 8x", "Aquila AM69|aquila am69",
])
fam("myr", "MYIR", "#6d4c41", "MY", ["myir"], [
    "MYC-Y6ULX|myc-y6ulx", "MYC-Y7Z010|myc-y7z010", "MYC-Y7Z020|myc-y7z020", "MYC-C8MMX|myc-c8mmx",
    "MYC-C8MMQ|myc-c8mmq", "MYD-C8MMX|myd-c8mmx", "MYD-C8MMQ|myd-c8mmq", "MYD-YA15XC|myd-ya15xc",
    "MYD-YT507H|myd-yt507h", "MYD-JX8MPQ|myd-jx8mpq",
])
fam("flx", "Forlinx", "#5d4037", "FX", ["forlinx"], [
    "OKMX8MP-C|okmx8mp-c", "OKMX8MM-C|okmx8mm-c", "OK3566-C|ok3566-c", "OK3568-C|ok3568-c", "OK3588-C|ok3588-c",
    "OK6254-C|ok6254-c", "OK-MX93|ok-mx93", "OK-MX8MPQ|ok-mx8mpq",
])


def norm(t):
    t = t.replace("®", " ").replace("™", " ")
    return " ".join(t.lower().split())


def variantes(k):
    """Variantes d'écriture d'un mot-clé : tiret ou espace, « + » ou « plus », « 2W » ou « 2 W »."""
    out = {k}
    for v in list(out):
        if "-" in v:
            out.add(v.replace("-", " "))
    for v in list(out):
        if v.endswith("+"):
            out.add(v[:-1] + " plus")
            out.add(v[:-1].rstrip() + "plus") if " " not in v[:-1].split()[-1] else None
        if v.endswith(" plus"):
            out.add(v[:-5] + "+")
    for v in list(out):
        w = re.sub(r"(\d)([wb])\b", r"\1 \2", v)           # 2w -> 2 w, 5b -> 5 b
        if w != v:
            out.add(w)
    return {" ".join(v.split()) for v in out if len(v.strip()) >= 4}


ABREGE = [("RECOMPUTER", "RC"), ("COOLPI", ""), ("UPSQUARED", "SQ"), ("UPXTREME", "XT"), ("UPCORE", "CORE"),
          ("UPBOARD", "BOARD"), ("MODELB", "B"), ("MODELA", "A"), ("DEVELOPERKIT", "DK"),
          ("DEVELOPMENTBOARD", "DB"), ("FUNCTIONEVBOARD", "EV"), ("CIRCUITPLAYGROUND", "CP"), ("OLINUXINO", "OL"),
          ("LICHEEPI", "LP"), ("LICHEE", "L"), ("BEAGLE", "B"), ("POCKET", "P"), ("VISIONFIVE", "VF")]


def code_de(prefixe, nom):
    c = re.sub(r"[^A-Z0-9]", "", re.sub(r"\s*\(.*\)", "", nom).upper().replace("+", "P"))
    for long, court in ABREGE:
        c = c.replace(long, court)
    for p in ("ORANGEPI", "BANANAPI", "BPI", "ODROID", "NANOPI", "KHADAS", "UDOO", "LUCKFOX", "YOUYEETOO", "ARMSOM",
              "MEKOTRONICS", "LATTEPANDA", "TINKERBOARD", "BEAGLEBONE", "ARMSOM", "FIREBEETLE2"):
        if c.startswith(p):
            c = c[len(p):] or c
    return (prefixe + c)[:20]


def modeles(f):
    cle, nom, couleur, prefixe, marques, liste = f
    out = []
    for m in liste:
        code = None
        if "=" in m.split("|")[0]:
            code, m = m.split("=", 1)
        parts = m.split("|")
        nom_m = parts[0].strip()
        mots = [norm(x) for x in parts[1:] if x.strip()]
        if not mots:                       # nom seul : le nom, et la marque devant si elle n'y est pas
            base = norm(nom_m)
            # un nom court sans marque (« X4 », « CM3 », « ZERO ») ne sert qu'avec la marque devant
            mots = [base] if len(base) >= 7 or any(base.startswith(x) for x in marques) or "pi " in base else []
            for mq in marques:
                if not base.startswith(mq) and not any(base.startswith(x) for x in marques):
                    mots.append(f"{mq} {base}")
            if cle == "opi":
                mots.append(base.replace("orange pi", "orangepi"))
            if cle == "bpi":
                court = base.replace("bpi-", "", 1)
                mots += [f"banana pi {court}", f"bananapi {court}", f"banana pi bpi-{court}"]
        kws = set()
        for k in mots:
            kws |= variantes(k)
        out.append((code or code_de(prefixe, nom_m), nom_m, sorted(kws, key=lambda x: (len(x), x))))
    return out


def toml_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def main():
    codes = {}
    print("# Catalogue des cartes suivies : familles, modèles et mots-clés. Ajouté d'office au démarrage (une fois),")
    print("# réimportable par Réglages → Importer… Fabriqué par scripts/catalogue-cartes.py ; l'import ajoute ou met à")
    print("# jour, sans rien retirer.")
    print("# Le mot-clé le plus long trouvé dans le titre d'un produit l'emporte ; un mot d'exclusion l'écarte.\n")
    for f in F:
        cle, nom, couleur = f[:3]
        print(f"[[famille]]\ncle = {toml_str(cle)}\nnom = {toml_str(nom)}\ncouleur = {toml_str(couleur)}\nactive = true\n")
        for code, nom_m, kws in modeles(f):
            if code in codes:
                sys.exit(f"code en double : {code} ({codes[code]} / {nom_m})")
            codes[code] = nom_m
            print(f"  [[famille.modele]]\n  code = {toml_str(code)}\n  nom = {toml_str(nom_m)}\n"
                  f"  mots_cles = [{', '.join(toml_str(k) for k in kws)}]\n")
    print(f"# {len(F)} familles, {len(codes)} modèles", file=sys.stderr)


if __name__ == "__main__":
    main()
