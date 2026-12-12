# btusb-build: кит сборки btusb.ko (+btbcm.ko, btintel.ko) для ТВ-приставки X96 Air v2 (s905x3/sm1)

Цель: модули ядра приставки Linux 4.9.113-arm32, vermagic ровно
`4.9.y SMP preempt mod_unload modversions ARMv7` (вендорский LOCALVERSION -
формат релиза "4.9.y", а не "4.9.113").

## Состав (все файлы в btusb-build/)

- `.github/workflows/build-btusb.yml` - сборка на GitHub Actions (ubuntu-22.04,
  gcc-10-arm-linux-gnueabihf, полный vmlinux -> Module.symvers ->
  M=drivers/bluetooth modules -> патч vermagic -> артефакты).
- `config_v12.txt` - конфиг ядра приставки (v12). Кладётся в дерево как .config.
- `patch_vermagic.py` - замена строки vermagic внутри .modinfo на
  "4.9.y SMP preempt mod_unload modversions ARMv7" с нулевым паддингом,
  размер файла не меняет. Также печатает состояние секции __versions
  (число записей, записи с crc==0 и непустым именем - признак неполного
  Module.symvers).
- `check_ko.py` - разбор ELF32 LSB (stdlib, struct): vermagic, наличие
  .modinfo/.gnu.linkonce.this_module/__versions, число записей __versions,
  записи с crc==0, CRC module_layout. `--strict` возвращает 1 при:
  vermagic не совпал, есть записи crc==0 с непустым именем,
  CRC module_layout не совпал с ожидаемым.
- `README.md` - этот файл.

## Выбор дерева исходников (что реально проверено)

- github.com/torvalds/linux - существует (WebFetch корневой страницы, 200,
  "Linux kernel source tree").
- тег `v4.9.113` в torvalds/linux - НЕ существует (gh api git refs, реальный
  ответ GitHub 404, не сетевой сбой). Теги 4.9.x живут не в torvalds/linux.
- github.com/stable/linux - WebFetch корня дал 404 (существование репозитория
  под этим именем не подтверждено).
- Ветви khadas/android_kernel_amlogic, CoreELEC/linux-amlogic и др. amlogic-
  деревьев - НЕ ПОЛУЧЕНО: api.github.com стабильно резался DPI
  (wsarecv "connection forcibly closed"), WebFetch tree-страниц github
  возвращает 404 (скрейпер не выполняет JS tree-страниц; корень репо
  при этом доступен). Это не ошибка кода, но подтвердить ветки/SHA
  сетевым запросом не удалось.

Итог: точный ref дерева НЕ подтверждён запросом. workflow принимает его
через inputs (kernel_repo, kernel_ref) и сам резолвит (git ls-remote,
20 попыток с паузами). Значение по умолчанию - torvalds/linux, v4.9 -
взято как единственная доступная 4.9-основа; ПЕРЕД первым запуском
замени на проверенное amlogic-дерево (см. ниже), иначе CRC module_layout
почти наверняка не совпадёт с приставкой.

Сетевой сбой github = не ошибка сборки: в workflow повсюду retry-циклы.

Почему amlogic-дерево предпочтительно (см. раздел "Ворота п.5"):
CRC module_layout считается от typeof(struct module) КОНКРЕТНОГО дерева.
Нативный btusb.ko приставки (donor_maxplus/btusb_extract/lib/modules/btusb.ko)
содержит __versions с CRC реального ядра: module_layout = 0xeb85c1ad.
Это значение зашито в check_ko.py как ожидаемое: если собранный .ko даёт
тот же CRC - struct module дерева совпал с вендорским, и CRC импортов
(usb_register_driver и т.п.) из полного Module.symvers тоже совпадут по
построению. Если не совпал - нужен вендорский источник CRC, варианты в
разделе "Ворота п.5".

## Как запустить

1. Создай пустой репозиторий (git init НЕ выполняется - по ограничению
   задачи; используй уже существующий репо, создал его не этот кит).
   Скопируй содержимое btusb-build/ в корень репо (сохранив .github/workflows).
2. GitHub Settings -> Actions -> General: read/write permissions для
   upload-artifact (стандартно включено).
3. Actions -> build-btusb -> Run workflow:
   - kernel_repo: URL проверенного дерева (amlogic 4.9, ARCH=arm),
   - kernel_ref: ветка/тег/SHA (git ls-remote резолвит сам).
   Сеть до github.com может резаться DPI: workflow сам повторяет попытки;
   при стабильном сбросе - запускай ещё раз или клонируй руками
   (см. ручной вариант).
4. Скачать артефакт `btusb-build-armv7`: btusb.ko, btbcm.ko, btintel.ko,
   Module.symvers, скрипты, логи build-vmlinux.log / build-modules.log.

Ручной вариант (если Actions недоступен): тот же порядок на любой машине
с gcc-10-arm-linux-gnueabihf (ubuntu-22.04): apt install, git clone <ref>,
cp config_v12.txt .config, scripts/config -m CONFIG_BT_HCIBTUSB -e
CONFIG_BT_HCIBTUSB_BCM -m CONFIG_BT_BCM -m CONFIG_BT_INTEL -d
CONFIG_BT_HCIBTUSB_RTL -d CONFIG_BT_HCIBTUSB_QCA -d CONFIG_BT_RTL -d
CONFIG_BT_QCA, make ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- olddefconfig,
make vmlinux, make modules_prepare, make M=drivers/bluetooth modules,
patch_vermagic.py, check_ko.py.

Порядок загрузки на приставке: insmod btintel.ko, insmod btbcm.ko,
insmod btusb.ko (зависимости btusb -> btbcm/btintel, CONFIG_BT_HCIUART=y
встроен в ядро). rfkil не трогать (CONFIG_RFKILL=y встроенный, btusb не
зависит).

## Что должно быть в артефакте и как проверить (для оркестратора)

- btusb.ko, btbcm.ko, btintel.ko - ELF32 LSB ARM, секция __versions есть,
  записей с crc==0 и непустым именем НЕТ, vermagic после патча ровно
  "4.9.y SMP preempt mod_unload modversions ARMv7".
- check_ko.py --strict --expect-module-layout-crc 0xeb85c1ad artifacts/*.ko
  должен вернуть 0. module_layout CRC 0xeb85c1ad - значение из нативного
  btusb.ko приставки (донор). Несовпадение = struct module дерева не тот:
  модуль НЕ загрузится (disagrees about version of symbol module_layout),
  меняй дерево/ref, не трогай .ko.
- Module.symvers приложен: если в __versions есть crc==0 - Module.symvers
  при M-сборке не подхватился (делай полный vmlinux ДО M=сборки; в workflow
  это так).

## Известные грабли сборки 4.9 gcc-10 (словарь, не выдумано сверх основного)

- gcc 11/12 (дефолт ubuntu-22.04/24.04 на arm-кросс не ставится как
  гну-10 тулчейн): в workflow явно gcc-10-arm-linux-gnueabihf + HOSTCC=gcc-10.
  gcc-10 на 4.9: новые -Warray-bounds/-Wstringop-overflow/-Wimplicit-fallthrough
  на arch/arm коде; без -Werror в kbuild 4.9 это ворнинги, не ошибки; если
  конкретный файл падает - KCFLAGS уже заданы (Wno-*) плюс при повторном
  падении добавлять адресно по логу (не общий флаг сломать не должен).
- modules_prepare без полного билда НЕ создаёт полный Module.symvers:
  modpost при M=сборке берёт CRC из ./Module.symvers; без vmlinux ИЛИ без
  готового Module.symvers записи __versions получают crc==0 -> ядро откажет
  (см. ворота ниже). Поэтому порядок строго: vmlinux -> modules_prepare ->
  M=drivers/bluetooth.
- CONFIG_BT_HCIBTUSB зависит от CONFIG_USB=y (в конфиге есть), btusb.c 4.9
  матчит 0b05:17cb через USB_VENDOR_AND_INTERFACE_INFO(0x0b05, 0xff, 0x01,
  0x01) с BTUSB_BCM_PATCHRAM, select BT_BCM у BT_HCIBTUSB_BCM - потому
  BT_BCM делаем =m, BT_HCIUART_BCM остаётся =n (не нужен).
- CONFIG_MODULE_SIG не задан, CONFIG_MODULE_FORCE_LOAD не задан: ядро не
  примет модули с crc==0 (versindex==0 -> try_to_force_load -> отказ) и не
  пропустит несовпадение CRC. Значит __versions с настоящими CRC -
  обязательно, не декорация.
- LOCALVERSION="" + LOCALVERSION_AUTO=y в конфиге: итоговый UTS_RELEASE
  даёт вендорское "4.9.y" только в самом вендорском дереве (git describe у
  amlogic-тега mainline НЕ произведёт "4.9.y"). Поэтому vermagic правится
  патчем, а не конфигом.
- Сборка "amlogic-дерево gcc-10" может падать на arch/arm/mach-meson и
  вендорских драйверах (не проверено - см. допущения). В этом случае
  вариант: тот же конфиг на mainline 4.9 + донорский Module.symvers только
  как источник CRC импортов (CRC module_layout всё равно считается от дерева:
  смотри сверку 0xeb85c1ad; не совпало -> не грузить).
- make olddefconfig может вернуть BT_BCM=y (default select): тогда btbcm.ko
  не появится (встроенный). scripts/config -m ... -d ... выше по шагам
  выставляют m до olddefconfig; если после olddefconfig CONFIG_BT_BCM=y -
  снова scripts/config -m CONFIG_BT_BCM и повторить olddefconfig.

## Ворота п.5: modpost без Module.symvers при CONFIG_MODVERSIONS - что решает ядро

Прямой ответ (что подтверждено кодом/фактами, что не подтверждено):

1. Механика ядра 4.9 (kernel/module.c, проверено по исходникам 4.9):
   check_version() на записи __versions: crc совпал -> ОК; crc==0 при
   наличии crc у символа в ядре -> "disagrees about version of symbol" ->
   отказ (FORCE_LOAD выключен, try_to_force_load не спасает); записи нет
   вовсе (пустая секция) -> warn "no symbol version for" и проверка
   пропускается -> загрузка продолжается (проблема не в этом случае).

2. Что делает modpost 4.9 без Module.symvers при сборке M= : точные детали
   (пишет ли он записи с crc==0 или вообще не пишет записи) мной НЕ
   прочитаны по коду scripts/modpost.c 4.9 - НЕ ПРОВЕРЕНО. Признак на
   артефакте однозначен в любом случае: check_ko.py печатает число записей
   __versions и записи с crc==0 и непустым именем. У нативного btusb.ko
   приставки (собран полным билдом ядра): 388 записей, crc==0 с непустым
   именем = 0. У сборки без полного Module.symvers такие записи будут -
   это отказ ядра при загрузке (пункт 1).

3. Вывод: настоящие CRC обязательны. Источники (по убыванию надёжности):
   a. Полный билд vmlinux ТЕМ ЖЕ деревом и конфигом (workflow так делает) -
      Module.symvers полный, CRC импортов и module_layout соответствуют
      дереву. Загрузится на приставке, только если struct module дерева
      совпадает с вендорским (сверка: module_layout CRC == 0xeb85c1ad).
   b. Донорский нативный .ko приставки (уже есть):
      donor_maxplus/btusb_extract/lib/modules/btusb.ko - __versions 388
      записей с настоящими CRC ядра приставки, включая module_layout
      0xeb85c1ad и usb_register_driver 0x751171b. Формат записей __versions
      в 4.9: 16 байт (u32 crc + до 12 байт имени, не null-terminated при
      длине 12) - подтверждено разбором донора. Из него можно собрать
      Module.symvers для modpost (0xCRC\tSYMBOL\tEXPORT_SYMBOL) как
      аварийный источник CRC импортов, если полное дерево недоступно.
      Реализация НЕ выполнена (п.5: оценить, не реализовать).
   c. kernel_core.bin приставки (v12/kernel_core.bin, 23MB): внутри есть
      ELF (офсет 17693404), строки __kcrctab (офсет 17674419),
      module_layout (17758792), vermagic "4.9.y" (17759840) - т.е. образ
      ядра с таблицами CRC реально лежит на диске, извлечение __kcrctab
      технически возможно (найти секцию __kcrctab_<sym>, прочитать 4 байта
      CRC, имена символов в строках образа). Целесообразность: да - как
      КОНТРОЛЬНАЯ СВЕРКА CRC собранного модуля (сравнить CRC импортов и
      module_layout с ядром приставки напрямую), НО не как источник для
      сборки: boot.img - это raw "ANDROID!" образ с zImage (секции не
      доступны, из него CRC не достать); kernel_core.bin - дамп с ELF,
      но перезапись CRC в .ko из него не заменяет modpost (CRC module_layout
      modpost считает от struct module дерева, не из файла). Итог:
      приоритет (a), при провале сверки - (b), (c) - контроль/последний
      резерв, не реализован.

## Непроверенные допущения (помечено явно)

- Существование и пригодность конкретной ветки amlogic-дерева
  (khadas/android_kernel_amlogic: ветки "amlogic-4.9"/"khadas-*" для sm1,
  CoreELEC/linux-amlogic, supremegamers, Stane1983 и т.п.) - НЕ ПРОВЕРЕНО
  (DPI резал api.github.com, WebFetch не проходит tree-страницы github;
  корень torvalds/linux - единственное подтверждённое существование).
  workflow принимает ref инпутом; значение по умолчанию v4.9 в torvalds/linux
  без подтверждения существования тега v4.9 (тег v4.9.113 в torvalds/linux
  точно отсутствует - подтверждено 404 от GitHub API).
- Совпадение struct module mainline 4.9 с вендорским (CRC module_layout
  0xeb85c1ad) - НЕ ИЗВЕСТНО до первого билда. Сверка встроена в check_ko.py.
- Поведение modpost 4.9 при отсутствии Module.symvers (пишет ли crc==0
  записи или опускает их) - НЕ прочитано по коду; признак (crc==0 named)
  ловится на артефакте в любом случае.
- Что вендор не патчил typeof/структуры экспортируемых USB-функций: CRC
  импортов из полного билда mainline совпадут с ядром приставки -
  правдоподобно (типы 4.9 стабильны), но не проверено до сверки.
- Выключение CONFIG_BT_RTL/CONFIG_BT_QCA не ломает зависимости btusb в
  4.9 Kconfig (select только у BT_HCIBTUSB_RTL/QCA, которые выключаем явно)
  - по памяти Kconfig 4.9, не проверено по файлу (raw fetch github резался).
- Сборка arch/arm mainline 4.9 с gcc-10 проходит без -Werror падает-мест:
  ворнинги задавлены KCFLAGS Wno-*; фатальные места не проверены до прогона.
- Формат записей __versions "16 байт" подтверждён только разбором донорского
  .ko (6208 % 16 == 0, имена обрезаны до 12 байт, 256 хвостовых пустых
  слотов - норма полного билда). Других .ko приставки не разбирал.
- Артефакты btbcm.ko/btintel.ko появляются только при CONFIG_BT_BCM=m /
  CONFIG_BT_INTEL=m после olddefconfig - в конфиге они были =n, шаг
  scripts/config это правит; если olddefconfig вернёт =y (default select)
  - нужен второй проход scripts/config -m (см. грабли).