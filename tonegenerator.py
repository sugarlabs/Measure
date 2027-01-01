# Copyright (C) 2026 Sugar Labs
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# You should have received a copy of the GNU General Public License
# along with this library; if not, write to the Free Software
# Foundation, 51 Franklin Street, Suite 500 Boston, MA 02110-1335 USA

import logging
import gi
gi.require_version('Gst', '1.0')
from gi.repository import Gst, GLib

logger = logging.getLogger('Measure')

# Initialize GStreamer
Gst.init(None)

RATE = 48000
SAMPLES_PER_BUFFER = RATE // 100  # 10ms buffers
VOLUME = 0.15
ATTACK = 0.005
RELEASE = 0.06
WATCHDOG = 2
SINK = 'autoaudiosink'

ELEMENTS = ['audiotestsrc', 'volume', 'audioconvert', 'audioresample', SINK]


class ToneGenerator(object):
    @classmethod
    def is_available(cls):
        for element in ELEMENTS:
            if Gst.ElementFactory.find(element) is None:
                return False
        return True

    def __init__(self):
        self._pipeline = None
        self._bus_watch_id = None
        self._watchdog_id = None
        self._done_cb = None

    def play(self, freq, duration=1, done_cb=None):
        self.stop()
        self._done_cb = done_cb

        pipeline_str = (
            f'audiotestsrc name=src wave=sine volume=1.0 '
            f'samplesperbuffer={SAMPLES_PER_BUFFER} '
            f'num-buffers={int(duration * RATE / SAMPLES_PER_BUFFER)} ! '
            f'audio/x-raw,format=F32LE,rate={RATE},channels=1 ! '
            f'volume name=envelope ! '
            f'audioconvert ! audioresample ! {SINK}'
        )

        try:
            self._pipeline = Gst.parse_launch(pipeline_str)

            src = self._pipeline.get_by_name('src')
            if src:
                src.set_property('freq', float(freq))

            envelope = self._pipeline.get_by_name('envelope')
            if envelope:
                try:
                    from gi.repository import GstController
                    control_source = GstController.InterpolationControlSource()
                    control_source.set_property('mode', GstController.InterpolationMode.LINEAR)
                    
                    control_binding = GstController.DirectControlBinding.new_absolute(
                        envelope, 'volume', control_source
                    )
                    envelope.add_control_binding(control_binding)

                    control_source.set(0, 0.0)
                    control_source.set(int(ATTACK * Gst.SECOND), VOLUME)
                    control_source.set(int((duration - RELEASE) * Gst.SECOND), VOLUME)
                    control_source.set(int(duration * Gst.SECOND), 0.0)
                except Exception as e:
                    logger.warning(f'ToneGenerator: could not set volume envelope: {e}')
                    envelope.set_property('volume', VOLUME)

            bus = self._pipeline.get_bus()
            bus.add_signal_watch()
            self._bus_watch_id = bus.connect('message', self._on_bus_message)

            self._watchdog_id = GLib.timeout_add(
                int((duration + WATCHDOG) * 1000), self._on_watchdog
            )

            res = self._pipeline.set_state(Gst.State.PLAYING)
            if res == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError('Failed to set GStreamer pipeline state to PLAYING')
        except Exception as e:
            logger.error(f'ToneGenerator: failed to start playback: {e}')
            self._finish()
            return

    def _on_bus_message(self, bus, message):
        t = message.type
        if t == Gst.MessageType.EOS:
            self._finish()
        elif t == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            logger.error(f'ToneGenerator error: {err} ({debug})')
            self._finish()
        return True

    def _on_watchdog(self):
        logger.warning('ToneGenerator: watchdog triggered, stopping pipeline')
        self._finish()
        return False

    def _finish(self):
        cb = self._done_cb
        self.stop()
        if cb:
            cb()

    def stop(self):
        if self._watchdog_id is not None:
            GLib.source_remove(self._watchdog_id)
            self._watchdog_id = None

        if self._pipeline is not None:
            if self._bus_watch_id is not None:
                bus = self._pipeline.get_bus()
                bus.remove_signal_watch()
                self._bus_watch_id = None
            try:
                self._pipeline.set_state(Gst.State.NULL)
            except Exception:
                pass
            self._pipeline = None

        self._done_cb = None

    def cancel(self):
        cb = self._done_cb
        self._done_cb = None
        self.stop()
        if cb:
            cb()
