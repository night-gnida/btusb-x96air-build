# README-btvendor: контракт HIDL impl ↔ libbt-vendor.so (Android 9, armv7a)

Источники (прочитаны из AOSP 9 android-9.0.0_r1, не по памяти):
- platform/system/bt android-9.0.0_r1 hci/include/bt_vendor_lib.h (заголовок контракта, скопирован дословно в bt_vendor_lib.h);
- platform/hardware/interfaces android-9.0.0_r1 bluetooth/1.0/default/vendor_interface.cc (+ .h, h4_protocol.cc, hci_internals.h);
- platform/hardware/interfaces android-9.0.0_r1 bluetooth/1.0/default/bluetooth_hci.cc (HIDL impl IBluetoothHci);
- torvalds/linux v4.9 include/net/bluetooth/hci_sock.h (+ hci_sock.c, hci_core.c, drivers/bluetooth/btusb.c) — поведение HCI-сокета 4.9.

## Что делает impl (vendor_interface.cc) — порядок вызовов

1. `dlopen("libbt-vendor.so", RTLD_NOW)` — имя ровно `libbt-vendor.so`.
   Строка: `static const char* VENDOR_LIBRARY_NAME = "libbt-vendor.so";`
2. `dlsym(lib_handle_, "BLUETOOTH_VENDOR_LIB_INTERFACE")` — символ ровно `BLUETOOTH_VENDOR_LIB_INTERFACE`.
   `static const char* VENDOR_LIBRARY_SYMBOL_NAME = "BLUETOOTH_VENDOR_LIB_INTERFACE";`
   При отсутствии: `Open unable to open libbt-vendor.so (dlopen failed: ...)` — это ровно та строка из журнала приставки.
3. `lib_interface_->init(&lib_callbacks, (unsigned char*)local_bda)` — обязателен возврат 0.
   `if (status) { ALOGE("%s unable to initialize vendor library: %d", ...); return false; }`
   В `init` НЕ вызывается никакой init_cb/alloc_mem из impl — только сохранение callbacks.
   `lib_callbacks` = { sizeof(lib_callbacks), fwcfg_cb, scocfg_cb, lpm_cb, audio_state_cb, alloc, dealloc, xmit_cb, epilog_cb, a2dp_offload_cb }.
4. `lib_interface_->op(BT_VND_OP_POWER_CTRL, &power_state)` — power_state = BT_VND_PWR_ON. Возврат не проверяется, но op вызывается.
5. `int fd_list[CH_MAX] = {0}; int fd_count = lib_interface_->op(BT_VND_OP_USERIAL_OPEN, &fd_list);`
   Контракт из bt_vendor_lib.h: USERIAL_OPEN получает `(int (*)[]) param` — указатель на int-массив из CH_MAX слотов (CH_CMD=0, CH_EVT=1, CH_ACL_OUT=2, CH_ACL_IN=3), библиотека ЗАПОЛНЯЕТ слоты и ВОЗВРАЩАЕТ количество fd. Возврат — число, не код ошибки.
   Проверки impl: `if (fd_count < 1 || fd_count > CH_MAX - 1) ... return false;` (CH_MAX=4 → допустимо 1..3), затем каждый `fd_list[i] != INVALID_FD` (INVALID_FD=-1). fd_count==1 → H4Protocol на одном fd; >1 → MctProtocol (fd_list[CH_EVT], fd_list[CH_ACL_IN]).
6. Сразу после этого impl создаёт `hci::H4Protocol(fd_list[0], intercept_events, acl_cb, sco_cb)` и `fd_watcher_.WatchFdForNonBlockingReads(fd_list[0], [h4_hci](int fd){ h4_hci->OnDataReady(fd); })`.
   ВЫВОД: **fd читает сам impl**, не библиотека. H4Protocol::OnDataReady читает 1 байт типа (HCI_PACKET_TYPE_COMMAND=1/ACL=2/SCO=3/EVENT=4), остальное — пакет; любой другой тип → LOG_ALWAYS_FATAL. H4Protocol::Send пишет writev(type_byte, packet) — на fd идёт H4-фрейм [type][packet].
7. `lib_interface_->op(BT_VND_OP_FW_CFG, nullptr)` — имплант НЕ завершает инициализацию сам: `initialize_complete_cb_` вызывается только из `OnFirmwareConfigured`, который запускается только из `firmware_config_cb`. Значит библиотека ОБЯЗАНА вызвать `fwcfg_cb(BT_VND_OP_RESULT_SUCCESS)` (синхронно в op — самое простое), иначе стек висит на initialize.
   OnFirmwareConfigured затем вызывает `op(BT_VND_OP_GET_LPM_IDLE_TIMEOUT, &lpm_timeout_ms)` — библиотека заполняет uint32_t ms — и `op(BT_VND_OP_LPM_SET_MODE, &mode)` (BT_VND_LPM_ENABLE).
8. Close(): `op(LPM_SET_MODE, DISABLE)`, StopWatchingFd, delete hci_, `op(USERIAL_CLOSE)`, `op(POWER_CTRL, OFF)`, `cleanup()`, dlclose. `BT_VND_OP_EPILOG` impl в 1.0-default НЕ вызывает (вызова нет в vendor_interface.cc) — обработчик оставлен no-op + epilog_cb для совместимости.

## Формат данных на fd

ВЫВОД (проверено по исходникам обеих сторон): **H4 wire format**. impl читает/пишет тип-байт первым (h4_protocol.cc: `read(fd, buffer, 1)` → `hci_packet_type_ = static_cast<HciPacketType>(buffer[0])`; Send: `iov[0]={&type,1}`, `iov[1]={data,len}`).

Ядро 4.9 наоборот: `hci_sock_sendmsg` (канал USER): `hci_skb_pkt_type(skb) = skb->data[0]; skb_pull(skb, 1);` — то есть КАЖДЫЙ байтовый поток в сокет обязан начинаться с тип-байта HCI_*_PKT (1/2/3/4 — совпадают с H4). `recvmsg` на HCI_CHANNEL_USER отдаёт skb->data БЕЗ тип-байта (btusb.c кладёт в skb только данные URB, тип хранится в hci_skb_pkt_type; hci_send_to_channel клонирует skb как есть).
СЛЕДСТВИЕ: **голый fd HCI-сокета нельзя отдать impl напрямую** — impl немедленно FATAL'ится на первом байте (не-H4 тип). Поэтому библиотека возвращает socketpair(AF_UNIX), а worker-поток классифицирует upstream-пакеты по длине заголовков и добавляет тип-байт; downstream снимает/передаёт как есть (ядро само съедает тип-байт в sendmsg). Классификация: ACL (4 байта hdr: handle+len LE), CMD (3 байта), SCO (3 байта), EVENT (2 байта); приоритет ACL → CMD → SCO → EVENT (порядок строгий по длине, столкновения только у pathological-коротких пакетов — остаточный риск, см. ниже).

## Константы ядра 4.9 (важно: НЕ значения из новых ядер)

Из v4.9 include/net/bluetooth/hci_sock.h: HCI_CHANNEL_RAW=0, **HCI_CHANNEL_USER=1**, HCI_CHANNEL_MONITOR=2, HCI_CHANNEL_CONTROL=3. В новых ядрах USER=2 — на 4.9.113 приставки нужен именно 1 (это проверено по исходнику 4.9, не по памяти). AF_BLUETOOTH=31 (bluetooth.h v4.9), BTPROTO_HCI=1, sockaddr_hci = {sa_family_t family; unsigned short dev; unsigned short channel;}. HCI_DEV_NONE=0xffff.

## Что делает библиотека (по opcode)

- init: сохранить callbacks, вернуть 0. bdaddr игнорируется.
- BT_VND_OP_POWER_CTRL: no-op, 0.
- BT_VND_OP_FW_CFG: синхронно g_cb->fwcfg_cb(BT_VND_OP_RESULT_SUCCESS), 0. (Обязательно — без этого initializeComplete не вызовется.)
- BT_VND_OP_USERIAL_OPEN: socketpair(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK); открыть socket(PF_BLUETOOTH,SOCK_RAW,BTPROTO_HCI), bind на hci_dev=persist.sys.btusb.hci (default 0), hci_channel=HCI_CHANNEL_USER_LOCAL(1); worker-поток poll(hci_fd, sp[1]); upstream recv→классифицировать→prepend type→write sp[1]; downstream read H4-поток из sp[1] (аккумулятор на частичные read)→send hci_fd [type][pkt] как есть; fill fd_list[0]=sp[0]; возврат 1 (impl: 1 fd = H4 single transport).
- BT_VND_OP_GET_LPM_IDLE_TIMEOUT: *(uint32_t*)param=3000, 0.
- BT_VND_OP_LPM_SET_MODE / LPM_WAKE_SET_STATE / SET_AUDIO_STATE / SCO_CFG / A2DP_OFFLOAD_START/STOP: no-op 0 (impl не требует callback'ов для них на этом пути; lpm_cb/scocfg_cb только логируются в impl).
- BT_VND_OP_USERIAL_CLOSE / cleanup: закрыть sp[0], g_stop=1, pthread_join (poll-цикл выходит за ≤500мс), закрыть hci_fd и sp[1].
- BT_VND_OP_EPILOG: epilog_cb(SUCCESS) если есть, 0 (impl в 9.0.0_r1 не вызывает; обработчик для совместимости с заголовком).
- malloc_cb/dealloc/xmit_cb не используются библиотекой (команды HCI не шлются — прошивку грузит ядро btusb/btbcm).

## Непроверенные допущения и риски

1. **impl сам читает fd и разбирает H4 — ПОДТВЕРЖДЕНО по исходнику** (vendor_interface.cc: H4Protocol + WatchFdForNonBlockingReads; h4_protocol.cc: строгий FATAL на тип≠1/2/3/4). Поэтому нужен proxy-поток, а не возврат сырого HCI fd. Если бы impl отдавал данные библиотеке через callback — подход был бы другим (библиотека бы читала hci-сокет сама и отдавала пакеты через callback, которого в bt_vendor_callbacks_t НЕТ).
2. **recv на HCI_CHANNEL_USER в 4.9 не доставляет тип-байт и cmsg не несёт pkttype** (проверено по hci_sock.c v4.9: hci_sock_recvmsg для USER/MONITOR только sock_recv_timestamp; cmsg pkttype отсутствует вовсе). Поэтому тип upstream-пакета выводится классификатором длин (ACL/CMD/SCO/EVENT). Реальные пакеты почти всегда однозначны, но короткая EVENT с plen==n-2 и одновременно валидный ACL-кадр той же длины n (dlen==n-4) неразличимы байтово — путь порчи одного пакета при совпадении. Для USB-донгла (btusb) ACL IN от контроллера — минимум 4 байта заголовка, события setup-фазы короткие; риск низкий, не нулевой. На vendor-ядре 4.9.113 поведение hci_sock может отличаться от upstream 4.9 — не проверялось на устройстве (adb не использовался).
3. **persist.sys.btusb.hci** читается через __system_property_get (libc), default 0. Свойство должно существовать до старта bluetooth-сервиса или библиотека молча возьмёт hci0.
4. hci0 должен быть UP (test_bit HCI_UP) к моменту USERIAL_OPEN — ядро вернёт -ENETDOWN из sendmsg иначе. Бинд канала USER сам по себе в 4.9 не требует CAP_NET_ADMIN (комментарий в hci_sock_sendmsg: "No permission check is needed for user channel since that gets enforced when binding the socket") — бинду нужна только поддержка модуля hci_sock (встроен в ядро).
5. BT_VND_OP_EPILOG impl не вызывает — закрытие идёт через USERIAL_CLOSE+cleanup; EPILOG-обработчик безвреден.
6. ABI: размер и порядок полей bt_vendor_interface_t / bt_vendor_callbacks_t — из HIDL-копии bt_vendor_lib.h (та, что компилируется в impl); системная копия system/bt/hci/include отличается косметически (extern "C", HC_BT_HDR, нет use_enhanced_sco) — раскладка callback-структур совпадает, проверено диффом.
7. H4 тип-байты (1/2/3/4) совпадают с ядерными HCI_COMMAND_PKT/HCI_ACLDATA_PKT/HCI_SCODATA_PKT/HCI_EVENT_PKT — без трансляции.
8. Сокет прибивается к hci_dev N при bind; «переключить донгл» без перезапуска сервиса нельзя (свойство читается один раз в USERIAL_OPEN).
9. -Werror в сборке: не должно быть предупреждений; pthread в bionic libc — отдельный -lpthread не линкуется (NDK r21e).

## Сборка (workflow build-btvendor.yml)

NDK r21e (dl.google.com прямая ссылка, unzip в $RUNNER_TEMP; 20 ретраев с паузой — DPI-сбросы), компилятор armv7a-linux-androideabi28-clang, флаги из задачи. Самопроверка: llvm-readelf -h (ELF32+ARM), DT_NEEDED только libc/liblog, llvm-nm -D --defined-only BLUETOOTH_VENDOR_LIB_INTERFACE — падение шага при несовпадении. Логи — logs-btvendor/ ветки build (if:always()), артефакт — out-btvendor/libbt-vendor.so ветки build (шаблон публикации скопирован из build-btusb.yml: checkout kit, fetch/checkout --orphan build, ретраи push 10×5с).