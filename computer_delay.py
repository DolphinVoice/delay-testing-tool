import time
import wave
from math import ceil
from pathlib import Path
from statistics import median
from unittest.mock import patch
import websocket
from dolphinvoice import speech_rec
from dolphinvoice.speech_rec.callbacks import SpeechTranscriberCallback

APP_ID = 'YOUR APP ID'
APP_SECRET = 'YOUR SECRET'
AUDIO_DIR = r'YOUR AUDIO FOLDER'


class Callback(SpeechTranscriberCallback):
    def __init__(self):
        self.first_packet_sent = None
        self.websocket_created = None
        self.started_received = None
        self.first_result = None
        self.has_started = False
        self.failed = False
        self.done = False
        self.packets = []
        self.ends = []

    def check_first_timed_event(self, message, received=None):
        received = time.perf_counter() if received is None else received
        if not self.has_started or self.first_result is not None:
            return
        if not isinstance(message, dict):
            return
        try:
            event_time = float((message.get('payload') or {}).get('time', 0))
        except (TypeError, ValueError):
            return
        if event_time != 0:
            self.first_result = received

    def started(self, message):
        self.started_received = time.perf_counter()
        self.has_started = True

    def result_changed(self, message):
        self.check_first_timed_event(message)

    def sentence_begin(self, message):
        self.check_first_timed_event(message)

    def sentence_end(self, message):
        received = time.perf_counter()
        self.check_first_timed_event(message, received)
        # Keep every end, including unmatched ones, to classify the final event correctly.
        self.ends.append((received, message))
        print(f'  SentenceEnd #{len(self.ends)} received', flush=True)

    def completed(self, message):
        self.check_first_timed_event(message)
        self.done = True

    def task_failed(self, message):
        self.failed = True
        self.check_first_timed_event(message)
        print('TaskFailed:', message)

    def warning_info(self, message):
        self.check_first_timed_event(message)
        print('Warning:', message)

    def channel_closed(self):
        pass


def get_delays(callback):
    first = None
    if callback.first_result is not None and callback.first_packet_sent is not None:
        first = (callback.first_result - callback.first_packet_sent) * 1000

    automatic, manual = [], []
    for index, (received, message) in enumerate(callback.ends):
        kind = 'manual' if index == len(callback.ends) - 1 else 'server'
        try:
            end_ms = float(message['payload']['time'])
        except (KeyError, TypeError, ValueError):
            print(f'  End #{index + 1} [{kind}]: N/A (missing audio offset)')
            continue
        fallback = False
        packet = next((p for p in callback.packets if p[0] < end_ms <= p[1]), None)
        if packet is None and callback.packets:
            last = callback.packets[-1]
            if end_ms > last[1] and received >= last[2]:
                packet = last  # Fall back only after the entire audio was sent.
                fallback = True
        if packet is not None and received >= packet[2]:
            delay = (received - packet[2]) * 1000
            # Classification by event order, not proof of the server's actual trigger.
            target = manual if index == len(callback.ends) - 1 else automatic
            target.append(delay)
            note = ' (last-packet fallback)' if fallback else ''
            print(f'  End #{index + 1} [{kind}]: {delay:.3f} ms{note}')
        else:
            print(f'  End #{index + 1} [{kind}]: N/A (no valid packet match)')
    return first, automatic, manual


def test_audio(client, path):
    callback = Callback()
    with wave.open(str(path), 'rb') as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate(),
                f.getcomptype()) != (1, 2, 16000, 'NONE'):
            raise ValueError('Expected mono 16-bit 16000 Hz PCM WAV')
        if f.getnframes() == 0:
            raise ValueError('Empty audio')
        print(f'  Duration: {f.getnframes() / 16000:.2f} s', flush=True)
        with client.create_transcriber(callback) as transcriber:
            transcriber.set_parameter({
                'lang_type': 'ja-JP', 'format': 'pcm', 'sample_rate': 16000,
                'enable_intermediate_result': True,
            })
            websocket_factory = websocket.WebSocketApp

            def create_websocket(*args, **kwargs):
                # Keep the first attempt's timestamp, including any retries.
                if callback.websocket_created is None:
                    callback.websocket_created = time.perf_counter()
                return websocket_factory(*args, **kwargs)

            with patch.object(websocket, 'WebSocketApp', create_websocket):
                start_result = transcriber.start()
            if start_result != 0:
                raise RuntimeError('Failed to start transcription')
            connection_ms = None
            if callback.websocket_created is not None and callback.started_received is not None:
                connection_ms = (callback.started_received - callback.websocket_created) * 1000
                print(f'  WebSocket-to-started: {connection_ms:.3f} ms', flush=True)
            frames_sent = 0
            audio = f.readframes(3840)
            while audio:
                if callback.failed or transcriber.send(audio) != 0:
                    raise RuntimeError('Failed to send audio')
                sent = time.perf_counter()
                if callback.first_packet_sent is None:
                    callback.first_packet_sent = sent
                start_ms = frames_sent / 16
                frames_sent += len(audio) // 2
                callback.packets.append((start_ms, frames_sent / 16, sent))
                time.sleep(len(audio) / 32000)
                audio = f.readframes(3840)
            print(f'  Sent {len(callback.packets)} packets; stopping...', flush=True)
            if transcriber.stop() != 0 or callback.failed or not callback.done:
                raise RuntimeError('Transcription did not complete successfully')
    # Match after completion to avoid callbacks racing with packet registration.
    return connection_ms, *get_delays(callback)


def latency_stats(values):
    if not values:
        return ['0', 'N/A', 'N/A', 'N/A']
    ordered = sorted(values)
    p95 = ordered[ceil(0.95 * len(ordered)) - 1]  # Nearest-rank percentile
    return [str(len(values)), f'{sum(values) / len(values):.3f}',
            f'{median(values):.3f}', f'{p95:.3f}']


def show_summary(first, automatic, manual, connection):
    rows = [
        ['Metric', 'Samples', 'Mean (ms)', 'Median (ms)', 'P95 (ms)'],
        ['WebSocket-to-started', *latency_stats(connection)],
        ['First-packet', *latency_stats(first)],
        ['Server-initiated tail', *latency_stats(automatic)],
        ['Manual tail', *latency_stats(manual)],
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    border = '+' + '+'.join('-' * (width + 2) for width in widths) + '+'
    print('\nSummary')
    print(border)
    for index, row in enumerate(rows):
        print('| ' + ' | '.join(value.ljust(width) for value, width in zip(row, widths)) + ' |')
        if index == 0:
            print(border)
    print(border)


def main():
    files = sorted(p for p in Path(AUDIO_DIR).rglob('*')
                   if p.is_file() and p.suffix.lower() == '.wav')
    if not files:
        raise SystemExit(f'No WAV files found in {AUDIO_DIR}')
    client = speech_rec.SpeechClient(app_id=APP_ID, app_secret=APP_SECRET)
    first_delays, automatic_delays, manual_delays = [], [], []
    connection_delays = []
    for index, path in enumerate(files, 1):
        print(f'\n[{index}/{len(files)}] {path.relative_to(AUDIO_DIR)}', flush=True)
        try:
            connection, first, automatic, manual = test_audio(client, path)
            if connection is not None:
                connection_delays.append(connection)
            if first is not None:
                first_delays.append(first)
            automatic_delays.extend(automatic)
            manual_delays.extend(manual)
            first_text = f'{first:.3f} ms' if first is not None else 'N/A'
            print(f'  First: {first_text}; valid server tails: {len(automatic)}; '
                  f'valid manual tails: {len(manual)}')
        except Exception as exc:
            print(f'Skipped {path.name}: {exc}')

    # Each valid audio contributes one first latency and at most one manual tail.
    # Automatic tails are pooled across all audios, not averaged per audio first.
    show_summary(first_delays, automatic_delays, manual_delays, connection_delays)


if __name__ == '__main__':
    main()