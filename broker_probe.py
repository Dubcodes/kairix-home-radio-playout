"""Optional integration check with amqtt and Paho. Loopback only."""
import asyncio
import json
import socket
import time

from amqtt.broker import Broker
import paho.mqtt.client as paho

from radio import MQTT, CommandQueue
from coordinator import Controller
from test_radio import FakeAudio, FakeScheduler, Clock


async def until(condition):
    deadline = time.monotonic() + 12
    while not condition():
        if time.monotonic() >= deadline: raise TimeoutError(str(condition))
        await asyncio.sleep(.05)


async def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    commands = CommandQueue(256)
    station = None
    scheduler = FakeScheduler()
    controller = Controller({'poll_seconds': .5, 'auto_start': True}, FakeAudio(), scheduler, Clock())
    controller.poll(controller.clock())
    for cycle in range(2):
        broker = Broker({'listeners': {'default': {'type':'tcp', 'bind':f'127.0.0.1:{port}'}},
                         'plugins': {'amqtt.plugins.authentication.AnonymousAuthPlugin': {'allow_anonymous': True}}})
        await broker.start()
        observer = paho.Client(paho.CallbackAPIVersion.VERSION2)
        seen = {}
        def record(client, userdata, msg):
            seen[msg.topic] = msg.payload
        observer.on_message = record
        observer.connect('127.0.0.1', port)
        observer.loop_start()
        try:
            await until(observer.is_connected)
            observer.subscribe('#', 1)
            base = 'test/radio'
            if station is None:
                observer.publish(base+'/command', 'start', qos=1, retain=True)
                await until(lambda: base+'/command' in seen)
                station = MQTT(dict(host='127.0.0.1', port=port, topic=base, device_id='probe',
                                    publish_progress=True), commands)
            key = 'homeassistant/number/probe/volume/config'
            await until(lambda: key in seen and base+'/availability' in seen)
            assert json.loads(seen.pop(key))['unique_id'] == 'probe_volume'
            assert commands.empty()
            observer.publish('homeassistant/status', 'online')
            await until(lambda: key in seen)
            station.publish({'volume': 55, 'position_ms': 120})
            await until(lambda: seen.get(base+'/availability') == b'online')
            assert json.loads(seen[base+'/state'])['position_ms'] == 120
            observer.publish(base+'/set/settings', '{"music_min":0,"music_max":0,"advert_volume":55}')
            await until(lambda: not commands.empty())
            controller.command(*commands.get_nowait()[:2])
            assert controller.values['advert_volume'] == 55 and controller.values['music_max'] == 0
            observer.publish(base+'/set/settings', '{"advert_min":0,"advert_max":0,"required_enabled":false}')
            await until(lambda: not commands.empty())
            controller.command(*commands.get_nowait()[:2])
            assert controller.values['advert_max'] == 0
            observer.publish(base+'/set/settings', '{"music_min":99,"music_max":0,"advert_volume":0}')
            await until(lambda: not commands.empty())
            controller.command(*commands.get_nowait()[:2])
            assert controller.values['advert_volume'] == 55
            if not cycle:
                observer.publish(base+'/command', 'viewer_show')
                await until(lambda: not commands.empty())
                controller.command(*commands.get_nowait()[:2])
                controller.tick()
                assert scheduler.calls == 1
                station.publish(controller.snapshot())
                await until(lambda: 'required_due' in json.loads(seen[base+'/state']))
            observer.publish(base+'/set/enabled', 'OFF')
            await until(lambda: not commands.empty())
            assert commands.get_nowait()[0] == 'stop'
            print('Discovery, availability, profile and Stop passed on cycle', cycle+1)
            if cycle:
                await asyncio.to_thread(station.close)
                await until(lambda: seen.get(base+'/availability') == b'offline')
        finally:
            observer.disconnect()
            observer.loop_stop()
            await broker.shutdown()
        if not cycle: await until(lambda: not station.client.is_connected())


if __name__ == '__main__':
    asyncio.run(main())
