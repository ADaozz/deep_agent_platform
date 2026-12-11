"use client";

import { Mic, Square } from "lucide-react";
import React, { useCallback, useEffect, useRef, useState } from "react";

import MatrixOrb from "@/components/ui/matrix-orb";

function fileNameFor(mime: string, seconds: number): string {
  const ext = mime.includes("ogg") ? "ogg" : mime.includes("mp4") ? "m4a" : "webm";
  return `voice-${Math.max(1, seconds)}s-${Date.now()}.${ext}`;
}

export function VoiceRecorderButton({
  disabled,
  onRecorded,
}: {
  disabled?: boolean;
  onRecorded: (file: File) => void;
}) {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const startedAtRef = useRef(0);
  const timerRef = useRef<number | undefined>(undefined);
  const errorTimerRef = useRef<number | undefined>(undefined);

  const stopTracks = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    window.clearInterval(timerRef.current);
    timerRef.current = undefined;
  }, []);

  const fail = useCallback((message: string) => {
    setError(message);
    window.clearTimeout(errorTimerRef.current);
    errorTimerRef.current = window.setTimeout(() => setError(null), 4000);
  }, []);

  useEffect(
    () => () => {
      const recorder = recorderRef.current;
      if (recorder?.state === "recording") recorder.stop();
      stopTracks();
      window.clearTimeout(errorTimerRef.current);
    },
    [stopTracks],
  );

  const stop = useCallback(() => {
    if (recorderRef.current?.state === "recording") {
      recorderRef.current.stop();
    }
  }, []);

  const start = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      fail("当前浏览器不支持录音");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime =
        typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported("audio/webm")
          ? "audio/webm"
          : "";
      const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      streamRef.current = stream;
      recorderRef.current = recorder;
      chunksRef.current = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data);
      };
      recorder.onstop = () => {
        const type = recorder.mimeType || "audio/webm";
        if (chunksRef.current.length > 0) {
          const recordedSeconds = Math.round((Date.now() - startedAtRef.current) / 1000);
          onRecorded(
            new File([new Blob(chunksRef.current, { type })], fileNameFor(type, recordedSeconds), { type }),
          );
        }
        chunksRef.current = [];
        recorderRef.current = null;
        setRecording(false);
        stopTracks();
      };
      recorder.start();
      startedAtRef.current = Date.now();
      setRecording(true);
      setSeconds(0);
      timerRef.current = window.setInterval(() => setSeconds((value) => value + 1), 1000);
    } catch {
      fail("无法访问麦克风，请检查权限");
      stopTracks();
    }
  }, [fail, onRecorded, stopTracks]);

  const toggle = () => {
    if (recording) stop();
    else void start();
  };

  return (
    <div className="relative flex items-center">
      {recording && (
        <div className="absolute bottom-full left-1/2 z-20 mb-2 flex -translate-x-1/2 items-center gap-2 rounded-full border border-neutral-200 bg-white/95 px-3 py-1.5 shadow-lg backdrop-blur dark:border-neutral-700 dark:bg-neutral-900/95">
          <MatrixOrb
            state="listening"
            size={22}
            labels={{ idle: "", listening: "", thinking: "" }}
            className="[&>span]:hidden"
          />
          <span className="text-xs font-medium tabular-nums text-neutral-700 dark:text-neutral-200">
            {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, "0")}
          </span>
        </div>
      )}
      {error && (
        <span className="absolute bottom-full left-1/2 z-20 mb-2 -translate-x-1/2 whitespace-nowrap rounded-lg bg-red-600 px-2.5 py-1 text-xs text-white">
          {error}
        </span>
      )}
      <button
        type="button"
        disabled={disabled}
        onClick={toggle}
        aria-label={recording ? "停止录音" : "录制语音"}
        className={`flex size-8 items-center justify-center rounded-full transition-colors disabled:opacity-40 ${
          recording
            ? "bg-red-500 text-white hover:bg-red-600"
            : "text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
        }`}
      >
        {recording ? <Square className="size-3.5" /> : <Mic className="size-4" />}
      </button>
    </div>
  );
}
