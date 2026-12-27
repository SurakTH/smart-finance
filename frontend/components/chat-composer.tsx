"use client";

import {
  forwardRef,
  useImperativeHandle,
  useRef,
  useState,
  type ClipboardEvent,
  type FormEvent,
} from "react";
import { Paperclip, Send, Square } from "lucide-react";
import { Button } from "./ui/button";
import { transferredFiles } from "../lib/chat-images";

export function isReviewCommand(text: string) {
  return /^(?:(?:ยืนยัน|ยกเลิก)(?:\s+[a-fA-F0-9]{8})?|ทวนอีกที|ทวนหน่อย|ทวนรายการ|สรุปที่จะบันทึก|ยกเลิกการกรอก|เริ่มใหม่)$/.test(
    text.trim(),
  );
}

export type ChatComposerHandle = {
  setText: (value: string) => void;
  focus: () => void;
  clear: () => void;
};

export const ChatComposer = forwardRef<
  ChatComposerHandle,
  {
    busy: boolean;
    compact: boolean;
    chatPending: boolean;
    activeJob?: string;
    stopping: boolean;
    chatFile: File | null;
    onAttachFiles: (files: File[]) => boolean;
    onClearFile: () => void;
    onStop: () => void;
    onFocusMobile: () => void;
    onSubmitText: (text: string) => Promise<boolean>;
  }
>(function ChatComposer(
  {
    busy,
    compact,
    chatPending,
    activeJob,
    stopping,
    chatFile,
    onAttachFiles,
    onClearFile,
    onStop,
    onFocusMobile,
    onSubmitText,
  },
  ref,
) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [text, setText] = useState("");

  useImperativeHandle(ref, () => ({
    setText(value: string) {
      setText(value);
      if (inputRef.current) {
        inputRef.current.value = value;
        inputRef.current.style.height = "auto";
        inputRef.current.style.height = Math.min(inputRef.current.scrollHeight, 144) + "px";
        inputRef.current.focus();
      }
    },
    focus() {
      inputRef.current?.focus();
    },
    clear() {
      setText("");
      if (inputRef.current) {
        inputRef.current.value = "";
        inputRef.current.style.height = "";
      }
    },
  }));

  function handlePaste(event: ClipboardEvent<HTMLFormElement>) {
    const files = transferredFiles(event.clipboardData);
    if (!files.length) return;
    event.preventDefault();
    if (!onAttachFiles(files)) return;
    const pasted = event.clipboardData.getData("text/plain");
    const input = inputRef.current;
    if (input && pasted) {
      const start = input.selectionStart;
      const end = input.selectionEnd;
      const next = (input.value.slice(0, start) + pasted + input.value.slice(end)).slice(0, 4000);
      input.value = next;
      setText(next);
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 144) + "px";
      const pos = Math.min(start + pasted.length, 4000);
      input.setSelectionRange(pos, pos);
    }
    input?.focus();
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const submittedRaw = text;
    const trimmed = submittedRaw.trim();
    if (!trimmed && !chatFile) return;
    const accepted = await onSubmitText(trimmed);
    if (accepted) {
      setText((cur) => (cur === submittedRaw ? "" : cur));
      if (inputRef.current && inputRef.current.value === submittedRaw) {
        inputRef.current.value = "";
        inputRef.current.style.height = "";
      }
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      onPaste={handlePaste}
      className="composer"
      aria-label="เขียนข้อความและแนบรูป"
    >
      <label className="chat-attach-button" title="แนบรูปสลิป">
        <Paperclip size={22} />
        <span className="sr-only">แนบรูปสลิปในแชท</span>
        <input
          className="sr-only"
          type="file"
          accept="image/jpeg,image/png,image/webp"
          disabled={busy}
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (!file) return;
            onAttachFiles([file]);
          }}
        />
      </label>
      <label className="sr-only" htmlFor="chat-text">
        ข้อความถึง AI
      </label>
      <textarea
        ref={inputRef}
        rows={1}
        value={text}
        onChange={(e) => {
          setText(e.currentTarget.value);
          e.currentTarget.style.height = "auto";
          e.currentTarget.style.height = Math.min(e.currentTarget.scrollHeight, 144) + "px";
        }}
        onFocus={onFocusMobile}
        onKeyDown={(e) => {
          if (e.key === "Escape" && chatFile && !busy) {
            e.preventDefault();
            onClearFile();
            return;
          }
          if (!compact && e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            e.currentTarget.form?.requestSubmit();
          }
        }}
        id="chat-text"
        name="text"
        placeholder={chatFile ? "เพิ่มข้อความประกอบรูป (ไม่บังคับ)…" : "ถามเรื่องเงิน หรือวางรูปสลิปที่นี่…"}
        required={!chatFile}
        maxLength={4000}
      />
      {activeJob && (
        <Button
          type="button"
          className="chat-stop"
          variant="outline"
          aria-label="หยุด AI"
          disabled={stopping}
          onClick={onStop}
        >
          <Square size={17} />
          <span>{stopping ? "กำลังหยุด…" : "หยุด"}</span>
        </Button>
      )}
      <Button
        disabled={
          busy ||
          (!text.trim() && !chatFile) ||
          (chatPending && (!!chatFile || !isReviewCommand(text)))
        }
        aria-label="ส่งข้อความ"
      >
        <Send size={18} />
      </Button>
    </form>
  );
});
