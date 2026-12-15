import asyncio
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch
from concurrent.futures import Future
from types import SimpleNamespace

from bleak.exc import BleakDBusError, BleakDeviceNotFoundError, BleakError

from config import SERVICE_UUID
from helpers.General_helper import connect
from helpers.QBLE_helper import BleakWorker, QBLESerial
from helpers.Qserial_helper import QSerial, Serial

graph = types.ModuleType("helpers.Qgraph_helper")
graph.QChart = type("QChart", (), {})
sys.modules.setdefault("helpers.Qgraph_helper", graph)
from SerialUI import mainWindow

try:
    from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot
except ImportError:
    from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot


class FakeBleClient:
    def __init__(self):
        self.is_connected = True
        self.start_calls = 0
        self.stop_calls = 0

    async def start_notify(self, _characteristic, _callback):
        self.start_calls += 1

    async def stop_notify(self, _characteristic):
        self.stop_calls += 1


class ReconnectClient(FakeBleClient):
    def __init__(self):
        super().__init__()
        self.is_connected = False
        self.mtu_size = 247
        self._backend = object()
        characteristic = object()
        service = SimpleNamespace(get_characteristic=lambda _uuid: characteristic)
        self.services = SimpleNamespace(get_service=lambda _uuid: service)

    async def connect(self, timeout):
        self.is_connected = True


class ControlledBleWorker(BleakWorker):
    def __init__(self):
        super().__init__()
        self.client = FakeBleClient()
        self.char_tx = object()
        self.pending = []

    def schedule(self, coroutine):
        future = Future()
        self.pending.append((coroutine, future))
        return future

    def complete_next(self):
        coroutine, future = self.pending.pop(0)
        try:
            asyncio.run(coroutine)
        except Exception as error:
            future.set_exception(error)
        else:
            future.set_result(None)


class Producer(QObject):
    received = pyqtSignal(bytearray)


class Consumer(QObject):
    def __init__(self):
        super().__init__()
        self.calls = 0

    @pyqtSlot(bytearray)
    def receive(self, _data):
        self.calls += 1


class FakeSerialPort(QObject):
    readyRead = pyqtSignal()

    def isOpen(self):
        return True

    def clear(self, _directions):
        return True

    def readAll(self):
        return b""

    def flush(self):
        return True


class SignalBus(QObject):
    sendFileRequest = pyqtSignal(object)
    sendTextRequest = pyqtSignal(bytes)
    sendLineRequest = pyqtSignal(bytes)
    sendLinesRequest = pyqtSignal(list)
    rxStartRequest = pyqtSignal()
    rxStopRequest = pyqtSignal()
    throughputStartRequest = pyqtSignal()
    throughputStopRequest = pyqtSignal()


class FakeTransport(QObject):
    sendFileRequest = pyqtSignal(object)
    sendTextRequest = pyqtSignal(bytes)
    sendLineRequest = pyqtSignal(bytes)
    sendLinesRequest = pyqtSignal(list)
    startTransceiverRequest = pyqtSignal()
    stopTransceiverRequest = pyqtSignal()
    startThroughputRequest = pyqtSignal()
    stopThroughputRequest = pyqtSignal()

    textLineTerminator = b"\n"

    def connect_receivedLines(self, _slot):
        pass

    def connect_receivedData(self, _slot):
        pass

    def disconnect_receivedLines(self, _slot):
        pass

    def disconnect_receivedData(self, _slot):
        pass

    def on_receivedLines(self, _lines):
        pass

    def on_receivedData(self, _data):
        pass


class FakeWidget:
    def setText(self, _text):
        pass

    def setEnabled(self, _enabled):
        pass


class BleDeviceControlsTests(unittest.TestCase):
    def setUp(self):
        self.worker = ControlledBleWorker()
        self.worker.client = None
        self.button = Mock()
        self.context = QBLESerial.__new__(QBLESerial)
        QObject.__init__(self.context)
        self.context.ui = SimpleNamespace(
            pushButton_BLEScan=self.button,
            pushButton_BLEConnect=Mock(),
            comboBoxDropDown_Device=Mock(),
            comboBoxDropDown_LineTermination_BLE=Mock(),
            statusBar=lambda: Mock(),
        )
        self.context.device = None
        self.context.device_info = {}
        self.context.device_operation = None
        self.context.device_connected = False
        self.context.device_scan_requested = False
        self.context.instance_name = "test"
        self.context.textLineTerminator = b"\r\n"
        self.context.scanDevicesRequest.connect(self.worker.start_scan)
        self.context.connectDeviceRequest.connect(self.worker.connect_device)
        self.context.disconnectDeviceRequest.connect(self.worker.disconnect_device)
        self.results = []
        self.logs = []
        self.worker.deviceListReady.connect(self.results.append)
        self.worker.logSignal.connect(lambda level, message: self.logs.append(message))
        self.worker.scanFinished.connect(self.context.on_scanFinished)
        self.worker.deviceRefreshed.connect(self.context.on_deviceRefreshed)
        self.worker.connectingSuccess.connect(self.context.on_connectingSuccess)
        self.worker.disconnectingSuccess.connect(self.context.on_disconnectingSuccess)
        self.scanner = MagicMock()
        self.scanner_factory = Mock(return_value=self.scanner)

    def advertise(self, device, *, service_uuids=(), local_name=None, rssi=-50):
        callback = self.scanner_factory.call_args.kwargs["detection_callback"]
        callback(device, SimpleNamespace(service_uuids=service_uuids, local_name=local_name, rssi=rssi))

    def test_adapter_off_then_successful_retry(self):
        device = SimpleNamespace(name="test", address="AA:BB")
        self.scanner.__aenter__.side_effect = [
            RuntimeError("Bluetooth adapter is powered off"),
            self.scanner,
        ]

        async def receive_advertisement(_duration):
            self.advertise(device, service_uuids=[SERVICE_UUID])

        with patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", side_effect=receive_advertisement) as sleep:
            QBLESerial.on_pushButton_BLEScan(self.context)
            self.button.setEnabled.assert_called_with(False)
            self.worker.complete_next()
            self.button.setEnabled.assert_called_with(True)
            self.assertEqual(self.results, [])
            self.assertTrue(any("turned on" in message and "powered off" in message
                                for message in self.logs))

            QBLESerial.on_pushButton_BLEScan(self.context)
            self.button.setEnabled.assert_called_with(False)
            self.worker.complete_next()
            self.button.setEnabled.assert_called_with(True)
            self.assertEqual(self.results, [[device]])
            self.assertEqual(self.scanner_factory.call_count, 2)
            self.assertEqual(self.scanner_factory.call_args.kwargs["scanning_mode"], "active")
            sleep.assert_awaited_once_with(6)

    def test_no_devices_still_allows_retry(self):
        with patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", new_callable=AsyncMock):
            QBLESerial.on_pushButton_BLEScan(self.context)
            self.worker.complete_next()
        self.button.setEnabled.assert_called_with(True)
        self.assertEqual(self.results, [[]])

    def test_cancelled_scan_still_allows_retry(self):
        with patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(self.worker._scanDevices())
        self.button.setEnabled.assert_called_with(True)
        self.assertEqual(self.results, [])
        self.scanner.__aexit__.assert_awaited_once()

    def test_first_open_scan_extends_without_unlocking_controls(self):
        device = SimpleNamespace(name="test", address="AA:BB")
        combo = self.context.ui.comboBoxDropDown_Device
        combo.count.return_value = 1
        combo.itemData.side_effect = [None, device]
        connect_button = self.context.ui.pushButton_BLEConnect
        window = SimpleNamespace(ble=self.context, ui=Mock(), handle_log=Mock(), instance_name="test")
        mainWindow.on_pushButton_toBLE(window)
        mainWindow.on_pushButton_toBLE(window)
        self.assertEqual(len(self.worker.pending), 1)
        self.button.setEnabled.assert_called_with(False)
        connect_button.setEnabled.assert_called_with(False)

        async def receive_advertisements(duration):
            self.button.setEnabled.assert_called_with(False)
            connect_button.setEnabled.assert_called_with(False)
            self.context.on_pushButton_BLEScan()
            self.context.on_pushButton_BLEConnect()
            self.assertFalse(self.worker.pending)
            if duration == 2:
                self.advertise(device, local_name="Activity Brick")
            else:
                self.advertise(device, service_uuids=[SERVICE_UUID])

        self.worker.deviceListReady.connect(self.context.on_deviceListReady)
        with patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", side_effect=receive_advertisements) as sleep:
            self.worker.complete_next()

        self.scanner_factory.assert_called_once()
        self.scanner.__aenter__.assert_awaited_once()
        self.scanner.__aexit__.assert_awaited_once()
        self.assertEqual(sleep.await_args_list, [call(2), call(4)])
        self.assertEqual(self.results, [[device]])
        self.assertEqual(device.name, "Activity Brick")
        self.button.setEnabled.assert_called_with(True)
        connect_button.setEnabled.assert_called_with(True)

    def test_first_open_scan_keeps_uuid_and_local_name_across_reports(self):
        initial = SimpleNamespace(name=None, address="AA:BB")
        latest = SimpleNamespace(name="cached name", address=initial.address)

        async def receive_advertisements(_duration):
            self.advertise(initial, service_uuids=[SERVICE_UUID.lower()], rssi=-60)
            self.advertise(initial, local_name="Activity Brick", rssi=-51)
            self.advertise(latest, rssi=-47)
            self.advertise(SimpleNamespace(name="Activity Brick", address="CC:DD"), local_name="Activity Brick")

        with patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", side_effect=receive_advertisements) as sleep:
            self.context.request_scan(2)
            self.worker.complete_next()

        sleep.assert_awaited_once_with(2)
        self.assertEqual(self.results, [[latest]])
        self.assertIs(self.results[0][0], latest)
        self.assertEqual(latest.name, "Activity Brick")
        self.assertTrue(any("RSSI: -47 dBm" in message for message in self.logs))

    def test_empty_device_list_clears_previous_selection(self):
        self.context.device = SimpleNamespace(name="test", address="AA:BB")
        combo = self.context.ui.comboBoxDropDown_Device
        combo.itemData.return_value = None
        combo.count.return_value = 0
        self.context.on_deviceListReady([])
        self.assertIsNone(self.context.device)
        self.context.ui.pushButton_BLEConnect.setEnabled.assert_called_with(False)

    def test_connect_timeout_blocks_duplicates_and_allows_retry(self):
        self.context.device = SimpleNamespace(name="test", address="AA:BB")
        connect_button = self.context.ui.pushButton_BLEConnect
        client = Mock(is_connected=False, connect=AsyncMock(side_effect=TimeoutError))
        with patch("helpers.QBLE_helper.BleakClient", return_value=client), \
             patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", new_callable=AsyncMock):
            self.context.on_pushButton_BLEConnect()
            self.context.on_pushButton_BLEConnect()
            self.context.on_pushButton_BLEScan()
            self.assertEqual(len(self.worker.pending), 1)
            self.button.setEnabled.assert_called_with(False)
            connect_button.setEnabled.assert_called_with(False)
            self.worker.complete_next()
            self.button.setEnabled.assert_called_with(True)
            connect_button.setEnabled.assert_called_with(True)
            connect_button.setText.assert_called_with("Connect")
            self.assertIsNone(self.worker.client)

            self.context.on_pushButton_BLEConnect()
            self.worker.complete_next()
        self.assertEqual(client.connect.await_count, 2)

    def test_connection_rescan_keeps_controls_disabled_until_retry_finishes(self):
        device = SimpleNamespace(name="test", address="AA:BB")
        self.context.device = device
        connect_button = self.context.ui.pushButton_BLEConnect
        initial = Mock(is_connected=False, connect=AsyncMock(side_effect=BleakDeviceNotFoundError(device.address)))
        retry = Mock(is_connected=False, connect=AsyncMock(side_effect=TimeoutError))

        async def receive_advertisement(_duration):
            self.button.setEnabled.assert_called_with(False)
            connect_button.setEnabled.assert_called_with(False)
            self.context.on_pushButton_BLEScan()
            self.context.on_pushButton_BLEConnect()
            self.assertFalse(self.worker.pending)
            self.advertise(device)

        with patch("helpers.QBLE_helper.BleakClient", side_effect=[initial, retry]), \
             patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", side_effect=receive_advertisement):
            self.context.on_pushButton_BLEConnect()
            self.worker.complete_next()

        retry.connect.assert_awaited_once()
        self.scanner_factory.assert_called_once()
        self.button.setEnabled.assert_called_with(True)
        connect_button.setEnabled.assert_called_with(True)

    def test_transient_bluez_failure_cleans_up_and_connects_using_exact_address(self):
        selected = SimpleNamespace(name="Activity", address="AA:BB")
        self.context.device = selected
        self.context.ui.comboBoxDropDown_Device.currentIndex.return_value = 0
        refreshed = SimpleNamespace(name=None, address="aa:bb")
        other = SimpleNamespace(name="Activity", address="CC:DD")
        error = BleakDBusError("org.bluez.Error.Failed", ["le-connection-abort-by-local"])
        initial = Mock(is_connected=True, connect=AsyncMock(side_effect=error))
        retry = ReconnectClient()

        async def disconnect():
            initial.is_connected = False

        initial.disconnect = AsyncMock(side_effect=disconnect)

        async def receive_advertisements(_duration):
            initial.disconnect.assert_awaited_once()
            self.advertise(other, local_name="Activity", service_uuids=[SERVICE_UUID])
            self.advertise(refreshed)

        with patch("helpers.QBLE_helper.BleakClient", side_effect=[initial, retry]) as clients, \
             patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
             patch("helpers.QBLE_helper.asyncio.sleep", side_effect=receive_advertisements):
            self.context.on_pushButton_BLEConnect()
            self.worker.complete_next()

        self.assertEqual([invocation.args[0] for invocation in clients.call_args_list], [selected, refreshed])
        self.assertIs(self.context.device, refreshed)
        self.context.ui.comboBoxDropDown_Device.setItemData.assert_called_once_with(0, refreshed)
        self.context.ui.pushButton_BLEConnect.setText.assert_called_with("Disconnect")

    def test_rescan_requires_unique_advertised_name_and_nus_at_new_address(self):
        selected = SimpleNamespace(name="Activity", address="AA:BB")
        first = SimpleNamespace(name=None, address="CC:DD")
        second = SimpleNamespace(name=None, address="EE:FF")
        for second_uuids in ([], [SERVICE_UUID]):
            with self.subTest(second_uuids=second_uuids):
                async def receive_advertisements(_duration):
                    self.advertise(first, service_uuids=[SERVICE_UUID])
                    self.advertise(first, local_name="Activity")
                    self.advertise(second, local_name="Activity", service_uuids=second_uuids)

                with patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory), \
                     patch("helpers.QBLE_helper.asyncio.sleep", side_effect=receive_advertisements):
                    if second_uuids:
                        with self.assertRaisesRegex(BleakError, "Multiple BLE serial devices"):
                            asyncio.run(self.worker._rescan_for_device(selected))
                    else:
                        self.assertIs(asyncio.run(self.worker._rescan_for_device(selected)), first)

    def test_authentication_and_missing_characteristic_fail_without_rescan(self):
        device = SimpleNamespace(name="Activity", address="AA:BB")
        authentication = BleakDBusError("org.bluez.Error.AuthenticationFailed", [])
        auth_client = Mock(is_connected=False, connect=AsyncMock(side_effect=authentication))
        incomplete = Mock(is_connected=True, connect=AsyncMock(), disconnect=AsyncMock())
        incomplete.services.get_service.return_value.get_characteristic.return_value = None
        async def disconnect():
            incomplete.is_connected = False

        incomplete.disconnect.side_effect = disconnect
        for client, message in (
            (auth_client, "Check pairing and authentication"),
            (incomplete, "missing its transmit or receive characteristic"),
        ):
            with self.subTest(message=message):
                self.context.device = device
                self.logs.clear()
                with patch("helpers.QBLE_helper.BleakClient", return_value=client) as clients, \
                     patch("helpers.QBLE_helper.BleakScanner", self.scanner_factory):
                    self.context.on_pushButton_BLEConnect()
                    self.worker.complete_next()
                clients.assert_called_once()
                self.scanner_factory.assert_not_called()
                self.assertTrue(any(message in log for log in self.logs))
                self.context.ui.pushButton_BLEConnect.setEnabled.assert_called_with(True)
        incomplete.disconnect.assert_awaited_once()

    def test_shared_deadline_cancels_retry_and_cleans_up(self):
        device = SimpleNamespace(name="Activity", address="AA:BB")
        initial = Mock(is_connected=False, connect=AsyncMock(side_effect=asyncio.TimeoutError))
        retry = Mock(is_connected=False)

        async def connect(**_kwargs):
            retry.is_connected = True
            await asyncio.Event().wait()

        async def disconnect():
            retry.is_connected = False

        retry.connect = AsyncMock(side_effect=connect)
        retry.disconnect = AsyncMock(side_effect=disconnect)

        async def attempt():
            await asyncio.wait_for(self.worker._connectDevice(device, timeout=10, reconnect=False), 1)

        with patch("helpers.QBLE_helper.BLETIMEOUT", 0.1), \
             patch("helpers.QBLE_helper.BleakClient", side_effect=[initial, retry]) as clients, \
             patch.object(self.worker, "_rescan_for_device", AsyncMock(return_value=device)):
            self.context.device = device
            asyncio.run(attempt())

        self.assertEqual(clients.call_count, 2)
        self.assertLess(retry.connect.call_args.kwargs["timeout"], 0.1)
        retry.disconnect.assert_awaited_once()
        self.assertIsNone(self.worker.client)
        self.context.ui.pushButton_BLEConnect.setEnabled.assert_called_with(True)

    def test_mtu_failure_uses_default_and_preserves_connection(self):
        self.context.device = SimpleNamespace(name="Activity", address="AA:BB")
        client = ReconnectClient()
        client._backend = type("BleakClientBlueZDBus", (), {})()
        client._backend._acquire_mtu = AsyncMock(side_effect=asyncio.TimeoutError)

        with patch("helpers.QBLE_helper.BleakClient", return_value=client) as clients:
            self.context.on_pushButton_BLEConnect()
            self.worker.complete_next()

        clients.assert_called_once()
        self.assertEqual(self.worker.mtu, 23)
        self.assertTrue(any("BLE MTU setup failed" in message for message in self.logs))
        self.context.ui.pushButton_BLEConnect.setText.assert_called_with("Disconnect")

    def test_client_setup_failure_restores_connect(self):
        self.context.device = SimpleNamespace(name="test", address="AA:BB")
        with patch("helpers.QBLE_helper.BleakClient", side_effect=RuntimeError("adapter unavailable")):
            self.context.on_pushButton_BLEConnect()
            self.worker.complete_next()
        self.context.ui.pushButton_BLEConnect.setEnabled.assert_called_with(True)
        self.button.setEnabled.assert_called_with(True)

    def test_disconnect_failure_preserves_disconnect_action(self):
        device = SimpleNamespace(name="test", address="AA:BB")
        self.context.device = self.worker.device = device
        self.context.ui.comboBoxDropDown_Device.itemData.return_value = device
        client = Mock(is_connected=True, connect=AsyncMock())

        async def disconnect():
            client.is_connected = False
            self.worker._handle_disconnected(client)

        client.disconnect = AsyncMock(side_effect=RuntimeError("still connected"))
        with patch("helpers.QBLE_helper.BleakClient", return_value=client):
            self.context.on_pushButton_BLEConnect()
            self.worker.complete_next()

        connect_button = self.context.ui.pushButton_BLEConnect
        connect_button.setText.assert_called_with("Disconnect")
        self.context.on_pushButton_BLEConnect()
        self.context.on_pushButton_BLEConnect()
        self.assertEqual(len(self.worker.pending), 1)
        connect_button.setEnabled.assert_called_with(False)
        self.worker.complete_next()
        connect_button.setText.assert_called_with("Disconnect")
        connect_button.setEnabled.assert_called_with(True)

        client.disconnect.side_effect = disconnect
        self.context.on_pushButton_BLEConnect()
        self.worker.complete_next()
        connect_button.setText.assert_called_with("Connect")
        connect_button.setEnabled.assert_called_with(True)


class BleLifecycleTests(unittest.TestCase):
    def test_repeated_start_schedules_one_subscription(self):
        worker = ControlledBleWorker()
        worker.start_transceiver()
        worker.start_transceiver()

        self.assertEqual(len(worker.pending), 1)
        self.assertEqual(worker.notification_state, worker.NOTIFY_STARTING)
        worker.complete_next()
        self.assertEqual(worker.client.start_calls, 1)
        self.assertEqual(worker.notification_state, worker.NOTIFY_STARTED)

    def test_stop_during_start_settles_stopped(self):
        worker = ControlledBleWorker()
        worker.start_transceiver()
        worker.stop_transceiver()
        worker.complete_next()

        self.assertEqual(worker.notification_state, worker.NOTIFY_STOPPING)
        worker.complete_next()
        self.assertEqual(worker.client.start_calls, 1)
        self.assertEqual(worker.client.stop_calls, 1)
        self.assertEqual(worker.notification_state, worker.NOTIFY_STOPPED)

    def test_start_during_stop_restarts_once(self):
        worker = ControlledBleWorker()
        worker.start_transceiver()
        worker.complete_next()
        worker.stop_transceiver()
        worker.start_transceiver()
        worker.complete_next()

        self.assertEqual(worker.notification_state, worker.NOTIFY_STARTING)
        worker.complete_next()
        self.assertEqual(worker.client.start_calls, 2)
        self.assertEqual(worker.client.stop_calls, 1)
        self.assertEqual(worker.notification_state, worker.NOTIFY_STARTED)

    def test_stale_start_cannot_mark_new_connection_started(self):
        worker = ControlledBleWorker()
        old_client = worker.client
        worker.start_transceiver()
        worker._reset_notification_state(preserve_wanted=True)
        worker.client = FakeBleClient()
        worker.char_tx = object()
        worker.start_transceiver()

        worker.complete_next()
        self.assertEqual(old_client.start_calls, 1)
        self.assertEqual(worker.notification_state, worker.NOTIFY_STARTING)
        worker.complete_next()
        self.assertEqual(worker.client.start_calls, 1)
        self.assertEqual(worker.notification_state, worker.NOTIFY_STARTED)

    def test_reconnect_uses_guarded_subscription_once(self):
        worker = ControlledBleWorker()
        worker.client = ReconnectClient()
        worker.device = SimpleNamespace(name="device")
        worker.reconnect = True
        worker.notification_wanted = True

        asyncio.run(worker._handle_reconnection())
        self.assertEqual(len(worker.pending), 1)
        self.assertEqual(worker.notification_state, worker.NOTIFY_STARTING)
        worker.complete_next()
        self.assertEqual(worker.client.start_calls, 1)


class SignalConnectionTests(unittest.TestCase):
    def test_consumers_each_receive_once_after_duplicate_connect_attempts(self):
        producer = Producer()
        terminal = Consumer()
        plotter = Consumer()

        for consumer in (terminal, plotter):
            self.assertTrue(connect(producer.received, consumer.receive, unique=True))
            self.assertTrue(connect(producer.received, consumer.receive, unique=True))

        producer.received.emit(bytearray(b"one notification"))
        self.assertEqual(terminal.calls, 1)
        self.assertEqual(plotter.calls, 1)

    def test_repeated_serial_start_retains_one_ready_read_connection(self):
        worker = Serial()
        worker.QSer = FakeSerialPort()
        calls = []
        worker.on_dataReady = lambda: calls.append(True)

        worker.on_startTransceiverRequest()
        worker.on_startTransceiverRequest()
        worker.QSer.readyRead.emit()
        self.assertEqual(len(calls), 1)

        worker.on_stopTransceiverRequest()
        worker.on_stopTransceiverRequest()
        worker.QSer.readyRead.emit()
        self.assertEqual(len(calls), 1)

    def test_repeated_ble_ready_starts_new_transport_once(self):
        bus = SignalBus()
        ble = FakeTransport()
        context = SimpleNamespace(
            ble=ble,
            receiverDemandActive=True,
            txrxReady_wired_to_ble=False,
            txrxReady_wired_to_serial=False,
            ui=SimpleNamespace(lineEdit_Text=Mock(), pushButton_SendFile=Mock()),
            textLineTerminator=b"",
            instance_name="test",
            handle_log=lambda *_args: None,
        )
        for name in (
            "sendFileRequest", "sendTextRequest", "sendLineRequest",
            "sendLinesRequest", "rxStartRequest", "rxStopRequest",
            "throughputStartRequest", "throughputStopRequest",
        ):
            setattr(context, name, getattr(bus, name))

        context.update_transmit_controls = lambda: mainWindow.update_transmit_controls(context)
        starts = []
        ble.startTransceiverRequest.connect(lambda: starts.append(True))
        mainWindow.update_sendreceive_targets_ble(context, True)
        mainWindow.update_sendreceive_targets_ble(context, True)
        self.assertEqual(len(starts), 1)

        mainWindow.update_sendreceive_targets_ble(context, False)
        mainWindow.update_sendreceive_targets_ble(context, True)
        self.assertEqual(len(starts), 2)

    def test_aggregate_demand_emits_only_on_transitions(self):
        bus = SignalBus()
        context = SimpleNamespace(
            serial=FakeTransport(),
            ble=FakeTransport(),
            chart=object(),
            ui=SimpleNamespace(
                pushButton_ReceiverStartStop=FakeWidget(),
                lineEdit_Text=FakeWidget(),
                pushButton_SendFile=FakeWidget(),
            ),
            isMonitoring=False,
            isPlotting=False,
            receiverDemandActive=False,
            txrxReady_wired_to_serial=True,
            txrxReady_wired_to_ble=True,
            instance_name="test",
            handle_log=lambda *_args: None,
        )
        context.update_transmit_controls = lambda: mainWindow.update_transmit_controls(context)
        context.sender = lambda: context
        context.rxStartRequest = bus.rxStartRequest
        context.rxStopRequest = bus.rxStopRequest
        context.throughputStartRequest = bus.throughputStartRequest
        context.throughputStopRequest = bus.throughputStopRequest
        starts, stops = [], []
        bus.rxStartRequest.connect(lambda: starts.append(True))
        bus.rxStopRequest.connect(lambda: stops.append(True))

        mainWindow.handle_ReceiverRunning(context, True)
        mainWindow.handle_ReceiverRunning(context, True)
        mainWindow.handle_ReceiverRunning(context, False)
        mainWindow.handle_ReceiverRunning(context, False)
        self.assertEqual((len(starts), len(stops)), (1, 1))


class TransmitControlsTests(unittest.TestCase):
    def setUp(self):
        self.bus = SignalBus()
        self.context = SimpleNamespace(
            serial=FakeTransport(), ble=FakeTransport(),
            ui=Mock(), receiverDemandActive=False,
            txrxReady_wired_to_serial=False, txrxReady_wired_to_ble=False,
            instance_name="test", handle_log=lambda *_args: None,
        )
        self.context.update_transmit_controls = lambda: mainWindow.update_transmit_controls(self.context)
        for name in (
            "sendFileRequest", "sendTextRequest", "sendLineRequest",
            "sendLinesRequest", "rxStartRequest", "rxStopRequest",
            "throughputStartRequest", "throughputStopRequest",
        ):
            setattr(self.context, name, getattr(self.bus, name))
        self.ble = Mock(
            ui=self.context.ui, device_info={}, device=SimpleNamespace(name="test"),
            instance_name="test", textLineTerminator=b"\r\n",
        )
        self.ble.txrxReadyChanged.emit.side_effect = lambda ready: mainWindow.update_sendreceive_targets_ble(self.context, ready)
        self.serial = Mock(
            ui=self.context.ui, instance_name="test", serialPort_previous="",
            serialPorts=[], serialPortNames=[],
        )
        self.context.ui.comboBoxDropDown_LineTermination.findText.return_value = 0
        self.context.ui.comboBoxDropDown_SerialPorts.findText.return_value = 0
        self.context.ui.comboBoxDropDown_BaudRates.findText.return_value = 0
        self.serial.txrxReadyChanged.emit.side_effect = lambda ready: mainWindow.update_sendreceive_targets_serial(self.context, ready)

    def serial_status(self, connected):
        QSerial.on_statusReady(self.serial, "test", "test", 115200, b"\r\n", connected)

    def assert_enabled(self, enabled):
        self.context.ui.lineEdit_Text.setEnabled.assert_called_with(enabled)
        self.context.ui.pushButton_SendFile.setEnabled.assert_called_with(enabled)

    def test_disconnect_either_transport_preserves_other_then_disables_last(self):
        for first in ("ble", "serial"):
            with self.subTest(first=first):
                self.serial_status(True)
                QBLESerial.on_connectingSuccess(self.ble, True)
                self.assert_enabled(True)
                if first == "ble":
                    QBLESerial.on_disconnectingSuccess(self.ble, True)
                    self.assert_enabled(True)
                    self.serial_status(False)
                else:
                    self.serial_status(False)
                    self.assert_enabled(True)
                    QBLESerial.on_disconnectingSuccess(self.ble, True)
                self.assert_enabled(False)

    def test_failed_ble_connection_preserves_usb_input(self):
        self.serial_status(True)
        QBLESerial.on_connectingSuccess(self.ble, False)
        self.assert_enabled(True)
        self.serial_status(False)
        self.assert_enabled(False)

    def test_receiver_start_stop_keeps_input_disabled_without_connections(self):
        self.context.isMonitoring = False
        self.context.isPlotting = False
        self.context.chart = object()
        self.context.sender = lambda: self.context
        for running in (True, False):
            mainWindow.handle_ReceiverRunning(self.context, running)
            self.assert_enabled(False)

    def test_ble_alone_and_reconnect_enable_input(self):
        QBLESerial.on_connectingSuccess(self.ble, True)
        self.assert_enabled(True)
        QBLESerial.on_disconnectingSuccess(self.ble, True)
        self.assert_enabled(False)
        QBLESerial.on_connectingSuccess(self.ble, True)
        self.assert_enabled(True)


if __name__ == "__main__":
    unittest.main()
