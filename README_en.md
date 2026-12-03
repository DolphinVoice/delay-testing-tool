# Delay Testing Tool

[日本語](README.md) | English

Batch-test audio files in a folder and report sample count, mean, median, and P95 in a table for WebSocket-to-started, first-packet, server-initiated tail, and manual tail latency.

## Usage

1. Install the dependency: `pip install dolphinvoice`.
2. Create a `test_wav` directory in the repository root and download the two WAV files below.
3. Set `APP_ID` and `APP_SECRET` at the top of `computer_delay.py`, then set `AUDIO_DIR = 'test_wav'`. To test other audio, specify its folder instead.
4. Run from the project directory: `python computer_delay.py`.

```bash
mkdir -p test_wav
curl -fL https://cdn.dolphinvoice.ai/blog/sns/Z-03_1.wav -o test_wav/Z-03_1.wav
curl -fL https://cdn.dolphinvoice.ai/blog/sns/Z-03_2.wav -o test_wav/Z-03_2.wav
```

The script recursively reads WAV files in the folder and its subfolders, testing them one at a time. Audio must be mono, 16-bit, 16000 Hz PCM WAV. Each packet contains up to 240 ms of audio; the final packet is recorded using its actual length.

## Measurement Definitions

### WebSocket-to-Started Latency

Time from the first call to `WebSocketApp` to create the connection until the client receives `TranscriptionStarted`, including connection retries during this interval.

```text
WebSocket-to-started = TranscriptionStarted receive time − WebSocket creation start time
```

### First-Packet Latency

After `TranscriptionStarted`, subtract the first packet's send completion time from the client receive time of the first event with `payload.time != 0`. The event is not limited to `TranscriptionResultChanged`.

```text
First-packet latency = Receive time of the first event with nonzero time − First packet send completion time
```

### Tail-Packet Latency

Use `SentenceEnd.payload.time` to identify the packet containing the sentence's audio endpoint, then calculate:

```text
Tail-packet latency = SentenceEnd receive time − Matched packet send completion time
```

`payload.time` must represent the cumulative sentence-end audio offset from the start of the audio, in milliseconds. The matching interval is `packet start offset < time <= packet end offset`.

If the reported offset exceeds the audio length, the script uses the last packet only when the end event arrives after that packet was sent. It marks this case `last-packet fallback`.

For each audio file, classify events by their `SentenceEnd` receive order:

- All events except the last count as server-initiated tails.
- The last event counts as a manual tail.
- If there is only one `SentenceEnd`, it counts only as a manual tail.

## Statistics

`Samples` is the valid sample count, `Mean` is the arithmetic mean, and `Median` is the median. P95 uses the nearest-rank method: sort the valid latencies in each category in ascending order and select the value at position `ceil(0.95 × sample count)`, counting from 1. All latency values are in milliseconds. With one sample, mean, median, and P95 all equal that value.

- Average WebSocket-to-started latency: average the valid connection startup latencies across audio files. Each file contributes at most one value.
- Average first-packet latency: average the valid first-packet latencies across all audio files. Each file contributes at most one value.
- Average server-initiated tail-packet latency: pool all valid non-final `SentenceEnd` latencies across all audio files, then average them. Do not first calculate per-file averages.
- Average manual tail-packet latency: average the valid final `SentenceEnd` latencies across all audio files. Each file contributes at most one value.

A category with one valid value displays that value; a category with no valid values displays `N/A`. Failed audio files are skipped. Tails with missing `time` or no valid packet match are excluded, but the preceding event is not reclassified as the final event.

## Logs and Results

During testing, the script displays file progress, audio duration, WebSocket-to-started latency, the number of `SentenceEnd` events received, and the number of packets sent. After each audio file completes, it displays each end event's category and latency, along with the first-packet latency and valid tail counts.

In the classification logs, `[server]` means server-initiated, and `[manual]` means manual.

The following are actual summary results from the latest test run:

```text
Summary
+-----------------------+---------+-----------+-------------+----------+
| Metric                | Samples | Mean (ms) | Median (ms) | P95 (ms) |
+-----------------------+---------+-----------+-------------+----------+
| WebSocket-to-started  | 2       | 133.879   | 133.879     | 191.648  |
| First-packet          | 2       | 1148.442  | 1148.442    | 1156.886 |
| Server-initiated tail | 167     | 604.733   | 556.916     | 1102.223 |
| Manual tail           | 2       | 480.424   | 480.424     | 502.178  |
+-----------------------+---------+-----------+-------------+----------+
```

These values represent this test run only. Actual latency varies with the dataset, network, and service conditions. Results are printed to the console and are not saved to a file. Warnings, failures, or missing values are reported separately.

## Notes

Client timestamps use the same monotonic clock. Use the same unit before subtracting them; they are not calendar timestamps. The server's `payload.time` is an audio offset and cannot be subtracted directly from a client timestamp.

The return of `send()` only indicates that the client's send call completed, not that the server received the packet. Tail latency may include silence waiting, network delay, and finalization triggered by `stop()`. Matching packets by audio offset does not reveal the server's actual decoding progress.


## License

The project code and accompanying documentation are provided under the [MIT License](LICENSE). Copyright (c) 2026 DolphinAI, K.K. Dependencies and audio data have their own licenses and usage terms. This project's MIT License does not grant additional rights to use or redistribute third-party audio.

Download the two WAV files above before running the example. Keep credentials entered in `APP_ID` and `APP_SECRET` private.
