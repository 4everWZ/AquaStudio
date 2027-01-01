import { useEffect, useRef, useState } from "react";
import { apiRequest } from "@/shared/api/client";
import styles from "./ChatPage.module.css";

type TopicMessage = { message_id: string; role: "user" | "assistant"; text: string };

export interface TopicSelection {
  requestId: string;
  revision: string;
  focus?: string;
}

export function ChatTopicDialog({
  selection, character, onClose, onContinue,
}: {
  selection: TopicSelection;
  character: string;
  onClose: () => void;
  onContinue: (target: Pick<TopicMessage, "message_id" | "text">) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [messages, setMessages] = useState<TopicMessage[]>();
  const target = useRef<HTMLLIElement>(null);

  useEffect(() => {
    dialog.current?.showModal();
    const request = new AbortController();
    void apiRequest<{ topic: { revision: string }; messages: TopicMessage[] }>("/api/v1/agent/chat/turns/{request_id}/topic", {
      pathParams: { request_id: selection.requestId }, signal: request.signal,
    }).then((result) => {
      if (!request.signal.aborted) setMessages(result.topic.revision === selection.revision ? result.messages : []);
    }).catch(() => {
      if (!request.signal.aborted) setMessages([]);
    });
    return () => request.abort();
  }, [selection.requestId, selection.revision]);

  useEffect(() => {
    target.current?.scrollIntoView?.({ block: "nearest" });
  }, [messages]);

  return (
    <dialog ref={dialog} className={styles.topicDialog} aria-label="话题脉络" onCancel={onClose}>
      <header>
        <strong>话题脉络</strong>
        <button type="button" onClick={onClose}>返回主线</button>
      </header>
      {!messages ? <p role="status">正在读取这段对话…</p> : !messages.length ? (
        <p role="alert">这段话题暂不可读，请回到主线核对引用。</p>
      ) : (
        <ol>
          {messages.map((item, index) => {
            const selected = selection.focus ? selection.focus === item.message_id : index === messages.length - 1;
            return (
              <li key={item.message_id} ref={selected ? target : undefined} aria-current={selected || undefined}>
                <div>
                  <strong>{item.role === "user" ? "我" : character}</strong>
                  <button type="button" onClick={() => onContinue({ message_id: item.message_id, text: item.text })}>
                    从这里继续
                  </button>
                </div>
                <p>{item.text}</p>
              </li>
            );
          })}
        </ol>
      )}
    </dialog>
  );
}
