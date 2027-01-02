import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { useAppSession } from "@/shared/hooks/useAppSession";
import { ChatMarkdown } from "./ChatMarkdown";
import { ReasoningControls } from "@/shared/ui/ReasoningControls";
import { inferenceDisplay } from "@/shell/InferenceStatusBadge";
import { AssistantAnswer, MemoryUpdatedPill, ToolActivityDisclosure } from "./AssistantAnswer";
import { useCompanion } from "./CompanionContext";
import { WorkbenchCompanion } from "./WorkbenchCompanion";
import { ChatHeaderMenu, focusMenuButtonByKey } from "./ChatHeaderMenu";
import styles from "./ChatPage.module.css";
import companionStyles from "./Companion.module.css";
import { OperatorChatCards } from "./OperatorChatCards";
import type { ActivitySection } from "./TaskActivityDrawer";
import { TemporaryChatDialog } from "./TemporaryChatDialog";
import {
  calmChatMessage,
  type ChatSubmissionPayload,
} from "./types";
import {
  DEFAULT_INPUT_PLACEHOLDER, EMPTY_STARTER_PROMPTS, parseVideoSelection,
  SHORTCUT_INPUTS, SHORTCUT_QUERIES, type ShortcutInputAction, type VideoRangeDraft,
} from "./chatComposer";
import { useOperatorChatStream } from "./useOperatorChatStream";
import { ChatTopicDialog, type TopicSelection } from "./ChatTopicDialog";

const TaskActivityDrawer = lazy(() => import("./TaskActivityDrawer").then(m => ({ default: m.TaskActivityDrawer })));

export function ChatPage({ routeTaskId }: { routeTaskId?: string } = {}) {
  const companion = useCompanion();
  return companion ? <ChatContent routeTaskId={routeTaskId} /> : (
    <WorkbenchCompanion chatVisible>
      <ChatContent routeTaskId={routeTaskId} />
    </WorkbenchCompanion>
  );
}

function ChatContent({ routeTaskId }: { routeTaskId?: string }) {
  const companion = useCompanion();
  const { status, settings } = useAppSession();

  const sectionRef = useRef<HTMLElement | null>(null);
  const timelineRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const timeline = timelineRef.current;
    const column = timeline?.parentElement;
    if (!column || !timeline) return;
    // The companion is portalled outside the scrolling feed.
    const scrollOverPet = (event: WheelEvent) => {
      if (event.ctrlKey || !(event.target instanceof Element) || !event.target.closest(".chat-pet-float")) return;
      const scale = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? timeline.clientHeight : 1;
      timeline.scrollTop += event.deltaY * scale;
    };
    column.addEventListener("wheel", scrollOverPet, { passive: true });
    return () => column.removeEventListener("wheel", scrollOverPet);
  }, []);
  const formRef = useRef<HTMLFormElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const videoIdRef = useRef<HTMLInputElement | null>(null);
  const activityToggleRef = useRef<HTMLButtonElement | null>(null);
  const modelDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const shortcutsPopupRef = useRef<HTMLDivElement | null>(null);
  const shortcutsToggleRef = useRef<HTMLButtonElement | null>(null);
  const shortcutsPanelRef = useRef<HTMLDivElement | null>(null);
  const rangeRowIdRef = useRef(0);
  const lastRangeFocusIdRef = useRef<number | null>(null);
  const [controlsPending, setControlsPending] = useState(false);
  const [reasoningSaving, setReasoningSaving] = useState(false);
  const [openMenu, setOpenMenu] = useState<"shortcuts" | "more" | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(Boolean(routeTaskId));
  const [drawerSection, setDrawerSection] = useState<ActivitySection>("activity");
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(routeTaskId ?? null);
  const priorRouteTask = useRef(routeTaskId);
  useEffect(() => {
    if (routeTaskId) {
      setSelectedTaskId(routeTaskId);
      setDrawerSection("activity");
      setDrawerOpen(true);
    } else if (priorRouteTask.current) {
      setDrawerOpen(false);
      setSelectedTaskId(null);
    }
    priorRouteTask.current = routeTaskId;
  }, [routeTaskId]);
  const [tempChatOpen, setTempChatOpen] = useState(false);

  const [selectedAction, setSelectedAction] = useState<ShortcutInputAction | null>(null);
  const [inputValue, setInputValue] = useState("");
  const [replyTo, setReplyTo] = useState<{ message_id: string; text: string } | null>(null);
  const [topic, setTopic] = useState<TopicSelection>();
  const sendSequence = useRef(0);
  const composerRetry = useRef<{ requestId: string; payload: string } | null>(null);
  const [videoId, setVideoId] = useState("");
  const [videoRanges, setVideoRanges] = useState<VideoRangeDraft[]>([]);

  const chat = useOperatorChatStream({
    timelineRef,
    controlsPending,
  });
  const priorScope = useRef<string | null>(null);
  useEffect(() => {
    if (priorScope.current && priorScope.current !== chat.scopeKey) {
      setReplyTo(null);
      setTopic(undefined);
      composerRetry.current = null;
      sendSequence.current += 1;
    }
    priorScope.current = chat.scopeKey;
  }, [chat.scopeKey]);

  const activeTopic = topic && chat.turns.some((turn) =>
    turn.request_id === topic.requestId && turn.topic?.revision === topic.revision
  ) ? topic : undefined;
  useEffect(() => {
    if (topic && !activeTopic) setTopic(undefined);
  }, [topic, activeTopic]);

  const resizeInput = useCallback(() => {
    const input = inputRef.current;
    if (!input || input.hidden) return;
    const timeline = timelineRef.current;
    const follow =
      timeline ? timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 36 : false;
    input.style.height = "auto";
    input.style.height = `${input.scrollHeight}px`;
    if (follow && timeline) {
      timeline.scrollTop = timeline.scrollHeight;
    }
  }, []);

  // Size chat viewport to visualViewport height so soft keyboards keep composer pinned cleanly
  useEffect(() => {
    const viewport = typeof window !== "undefined" ? window.visualViewport : null;
    const shell = sectionRef.current?.closest<HTMLElement>(".win-main-shell") ?? null;

    const sizeChat = () => {
      if (shell && viewport?.scale === 1) {
        shell.style.setProperty("--operator-chat-height", `${viewport.height}px`);
      } else if (shell) {
        shell.style.removeProperty("--operator-chat-height");
      }
      resizeInput();
    };

    sizeChat();
    viewport?.addEventListener("resize", sizeChat);
    window.addEventListener("resize", resizeInput);
    return () => {
      viewport?.removeEventListener("resize", sizeChat);
      window.removeEventListener("resize", resizeInput);
      shell?.style.removeProperty("--operator-chat-height");
    };
  }, [resizeInput]);

  useEffect(() => {
    resizeInput();
  }, [inputValue, selectedAction, resizeInput]);

  // Focus newly added video range row end input
  useEffect(() => {
    const focusId = lastRangeFocusIdRef.current;
    if (focusId === null) return;
    lastRangeFocusIdRef.current = null;
    const endInput = formRef.current?.querySelector<HTMLInputElement>(
      `[data-range-id="${focusId}"] input[name="end"]`
    );
    endInput?.focus();
  }, [videoRanges]);

  // Focus first shortcut menu item when shortcuts menu opens
  useEffect(() => {
    if (openMenu === "shortcuts") {
      shortcutsPanelRef.current
        ?.querySelector<HTMLButtonElement>("button:not(:disabled)")
        ?.focus({ preventScroll: true });
    }
  }, [openMenu]);

  // Close shortcuts menu and model error details on outside pointer or focus move
  useEffect(() => {
    if (typeof document === "undefined") return;
    const onOutside = (event: Event) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (
        openMenu === "shortcuts" &&
        shortcutsPopupRef.current &&
        !shortcutsPopupRef.current.contains(target)
      ) {
        setOpenMenu(null);
      }
      if (modelDetailsRef.current?.open && !modelDetailsRef.current.contains(target)) {
        modelDetailsRef.current.open = false;
      }
    };
    document.addEventListener("pointerdown", onOutside);
    document.addEventListener("focusin", onOutside);
    return () => {
      document.removeEventListener("pointerdown", onOutside);
      document.removeEventListener("focusin", onOutside);
    };
  }, [openMenu]);

  const focusComposer = useCallback(
    (actionOverride?: ShortcutInputAction | null) => {
      const targetAction = actionOverride === undefined ? selectedAction : actionOverride;
      window.requestAnimationFrame(() => {
        if (targetAction === "full_video") {
          videoIdRef.current?.focus({ preventScroll: true });
        } else {
          inputRef.current?.focus({ preventScroll: true });
        }
      });
    },
    [selectedAction]
  );

  const selectAction = useCallback((action: ShortcutInputAction | null) => {
    setSelectedAction(action);
  }, []);

  const addVideoRangeRow = useCallback(() => {
    if (chat.pending) return;
    const nextId = ++rangeRowIdRef.current;
    lastRangeFocusIdRef.current = nextId;
    setVideoRanges((prev) => [...prev, { id: nextId, part: "1", start: "0", end: "" }]);
  }, [chat.pending]);

  const removeVideoRangeRow = useCallback((id: number) => {
    setVideoRanges((prev) => prev.filter((row) => row.id !== id));
  }, []);

  const updateVideoRangeField = useCallback(
    (id: number, field: "part" | "start" | "end", value: string) => {
      setVideoRanges((prev) =>
        prev.map((row) => (row.id === id ? { ...row, [field]: value } : row))
      );
    },
    []
  );

  const buildSubmission = useCallback((): ChatSubmissionPayload => {
    if (selectedAction === "full_video") {
      const selection = parseVideoSelection(videoId, videoRanges);
      return {
        message: `看完整视频：${selection.bvid}`,
        ...(replyTo ? { reply_to_message_id: replyTo.message_id } : {}),
        intent: { action: "full_video" },
        video_selection: selection,
      };
    }

    const topic = inputValue.trim();
    const shortcut = selectedAction ? SHORTCUT_INPUTS[selectedAction] : null;
    if (!shortcut || !selectedAction) {
      return { message: topic, ...(replyTo ? { reply_to_message_id: replyTo.message_id } : {}) };
    }

    const hasVideoFields =
      selectedAction === "agent_task" && (Boolean(videoId.trim()) || videoRanges.length > 0);
    const selection = hasVideoFields ? parseVideoSelection(videoId, videoRanges) : undefined;
    const command = shortcut.command || "";
    const message = command && topic ? `${command}：${topic}` : topic || command;
    const intent: ChatSubmissionPayload["intent"] =
      topic && selectedAction !== "agent_task"
        ? { action: selectedAction, topic }
        : { action: selectedAction };

    return {
      ...(selection ? { video_selection: selection } : {}),
      ...(replyTo ? { reply_to_message_id: replyTo.message_id } : {}),
      message,
      intent,
    };
  }, [inputValue, selectedAction, videoId, videoRanges, replyTo]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (reasoningSaving) return;
    let payload: ChatSubmissionPayload;
    try {
      payload = buildSubmission();
    } catch (error) {
      chat.setMessage(calmChatMessage(error instanceof Error ? error.message : String(error)), true);
      return;
    }

    const sequence = ++sendSequence.current;
    const snapshot = { inputValue, selectedAction, videoId, videoRanges, replyTo };
    const encoded = JSON.stringify(payload);
    const retryId = composerRetry.current?.payload === encoded ? composerRetry.current.requestId : undefined;
    composerRetry.current = null;
    setInputValue("");
    setVideoId("");
    setVideoRanges([]);
    selectAction(null);
    focusComposer(null);

    setReplyTo(null);
    void chat.submit(payload, {
      fromComposer: true, requestId: retryId,
      onFailed: (requestId) => {
        // Recovery belongs to the failed submission, never to a later draft.
        if (sendSequence.current !== sequence || inputRef.current?.value) return;
        composerRetry.current = { requestId, payload: encoded };
        setInputValue(snapshot.inputValue);
        setVideoId(snapshot.videoId);
        setVideoRanges(snapshot.videoRanges);
        setSelectedAction(snapshot.selectedAction);
        setReplyTo(snapshot.replyTo);
      },
    });
  };

  const handleComposerKeyDown = (event: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing &&
      event.keyCode !== 229
    ) {
      event.preventDefault();
      formRef.current?.requestSubmit();
    }
  };

  const liveAuto = chat.automationStatus ?? (status?.automation
    ? {
        state: status.automation.state,
        policy: {
          enabled: status.automation.enabled,
          emergency: status.automation.emergency,
        },
      }
    : null);
  const liveAutoState = liveAuto?.state || "";
  const liveAutoEmergency = liveAuto?.policy?.emergency === true;
  const liveAutoStarting = liveAutoState === "starting";
  const liveAutoDraining = liveAutoState === "draining" || liveAutoState === "stopping";
  const liveAutoRunning =
    !liveAutoEmergency &&
    (liveAutoState === "running" ||
      (liveAuto?.policy?.enabled === true &&
        !liveAutoStarting &&
        !liveAutoDraining &&
        liveAutoState !== "off" &&
        liveAutoState !== "blocked"));

  const quickOpsDisabled =
    chat.pending || controlsPending || liveAutoStarting || liveAutoDraining || liveAutoEmergency;
  const quickOpsLabel = liveAutoEmergency
    ? "运营已紧停"
    : liveAutoStarting
      ? "运营启动中…"
      : liveAutoDraining
        ? "运营收尾中…"
        : liveAutoRunning
          ? "停止运营"
          : "开始运营";
  const quickOpsState = liveAutoEmergency
    ? "emergency"
    : liveAutoStarting
      ? "starting"
      : liveAutoDraining
        ? "stopping"
        : liveAutoRunning
          ? "running"
          : "off";

  const handleQuickOperationsToggle = () => {
    if (quickOpsDisabled) return;
    setOpenMenu(null);
    if (liveAutoRunning) {
      void chat.submit(
        { message: "停止自主运营", intent: { action: "stop" } },
        { fromComposer: false }
      );
    } else {
      void chat.submit(
        { message: "开始自主运营", intent: { action: "start_operations" } },
        { fromComposer: false }
      );
    }
  };

  const handleShortcutClick = (action: string) => {
    if (chat.pending) return;
    setOpenMenu(null);
    if (action === "toggle_operations") {
      handleQuickOperationsToggle();
      return;
    }
    if (Object.hasOwn(SHORTCUT_QUERIES, action)) {
      focusComposer();
      void chat.submit(
        { message: SHORTCUT_QUERIES[action], intent: { action } },
        { fromComposer: false }
      );
      return;
    }
    if (action in SHORTCUT_INPUTS) {
      const typed = action as ShortcutInputAction;
      selectAction(typed);
      focusComposer(typed);
    }
  };

  const handleClearChat = async () => {
    const cleared = await chat.clearChat();
    if (cleared) {
      setReplyTo(null);
      setTopic(undefined);
      setDrawerOpen(false);
      setInputValue("");
      setVideoId("");
      setVideoRanges([]);
      selectAction(null);
      focusComposer(null);
    }
  };

  const modelInfo = inferenceDisplay(status, settings);
  const modelFailed = modelInfo.connected === false;
  const modelDetail = modelFailed
    ? calmChatMessage(status?.context?.profile_error || "Omni API 暂未连接")
    : "";

  const videoMode = selectedAction === "full_video";
  const showVideoFields = videoMode || selectedAction === "agent_task";
  const currentShortcut = selectedAction ? SHORTCUT_INPUTS[selectedAction] : null;
  const hasComposerInput = videoMode
    ? Boolean(videoId.trim())
    : Boolean(inputValue.trim() || selectedAction);
  const showEmptyState =
    chat.turns.length === 0 && !chat.nextCursor && !chat.historyNote;

  return (
    <section
      ref={sectionRef}
      data-section="chat"
      className={`operator-chat ${styles.chatRoot}`}
    >
      <header className="operator-chat-heading">
        <h1 id="operator-chat-title">{chat.characterTitle}</h1>
        <div className="operator-chat-heading-actions">
          <button
            type="button"
            id="operator-chat-ops-quick"
            className="chat-ops-quick"
            data-state={quickOpsState}
            disabled={quickOpsDisabled}
            aria-busy={liveAutoStarting || liveAutoDraining}
            onClick={handleQuickOperationsToggle}
          >
            <span className="chat-ops-dot" aria-hidden="true" />
            <span>{quickOpsLabel}</span>
          </button>
          <ChatHeaderMenu
            open={openMenu === "more"}
            pending={chat.pending}
            character={companion?.character ?? null}
            onToggleOpen={() => {
              if (modelDetailsRef.current) modelDetailsRef.current.open = false;
              setOpenMenu((prev) => (prev === "more" ? null : "more"));
            }}
            onClose={() => setOpenMenu((prev) => (prev === "more" ? null : prev))}
            onOpenTemporaryChat={() => setTempChatOpen(true)}
            onClearChat={() => void handleClearChat()}
            onNotify={(msg, isErr) => chat.setMessage(msg, Boolean(isErr))}
          />
          <button
            id="private-call-open"
            className="chat-activity-toggle"
            type="button"
            aria-label="私有语音通话"
            hidden={!companion?.callAvailable}
            disabled={!companion?.callAvailable}
            onClick={companion?.openCall}
          >
            电话
          </button>
          <button
            ref={activityToggleRef}
            id="chat-activity-toggle"
            className="chat-activity-toggle"
            type="button"
            aria-expanded={drawerOpen}
            aria-pressed={drawerOpen}
            data-active={drawerOpen ? "true" : "false"}
            aria-controls="chat-activity"
            aria-label={chat.attentionCount ? `面板，${chat.attentionCount} 项更新` : "面板"}
            onClick={() => {
              setDrawerOpen((prev) => {
                const next = !prev;
                if (next) {
                  setSelectedTaskId(null);
                  setDrawerSection("activity");
                }
                return next;
              });
            }}
          >
            {chat.attentionCount ? `面板 · ${chat.attentionCount}` : "面板"}
          </button>
        </div>

        <span
          id="operator-chat-model-state"
          className="operator-chat-model-state"
          role="status"
          hidden={modelFailed}
        >
          {modelFailed ? "" : modelInfo.connection}
        </span>
        <details
          ref={modelDetailsRef}
          id="operator-chat-model-details"
          className="operator-chat-model-state operator-chat-model-details"
          hidden={!modelFailed}
          onKeyDown={(event) => {
            if (event.key === "Escape" && event.currentTarget.open) {
              event.currentTarget.open = false;
              event.currentTarget.querySelector("summary")?.focus({ preventScroll: true });
            }
          }}
        >
          <summary>连接异常</summary>
          <div className="operator-chat-menu">
            <p id="operator-chat-model-error">{modelDetail}</p>
            <a href="#settings">查看 Omni 服务能力</a>
          </div>
        </details>
      </header>

      <div
        className={`${styles.chatWorkspace} ${drawerOpen ? styles.chatWorkspaceDrawerOpen : ""}`.trim()}
      >
        <div className={styles.chatColumn}>
          <div className={companionStyles.chatPetSlot} ref={companion?.setChatSlot} />
          <div id="operator-chat-timeline" ref={timelineRef} className="operator-chat-timeline">
            <div className="operator-chat-older">
          <button
            id="operator-chat-older"
            type="button"
            hidden={!chat.nextCursor}
            disabled={chat.olderPending}
            onClick={() => void chat.loadOlder()}
          >
            加载更早消息
          </button>
          <p
            id="operator-chat-history-note"
            className="hint"
            role="status"
            hidden={!chat.historyNote}
          >
            {chat.historyNote}
          </p>
        </div>

        {showEmptyState && (
          <div className="operator-chat-empty">
            <p className="operator-chat-empty-title">有什么可以帮你的？</p>
            <div className="operator-chat-starters">
              {EMPTY_STARTER_PROMPTS.map((item) => (
                <button
                  key={item.label}
                  type="button"
                  className="operator-chat-starter"
                  onClick={() => {
                    setInputValue(item.prompt);
                    focusComposer();
                  }}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>
        )}

        <div id="operator-chat-feed" className="operator-chat-feed" role="log" aria-label="私聊消息">
          {chat.turns.map((turn) => {
            const running = chat.transients[turn.request_id];
            const status = turn.execution?.status;
            const active = Boolean(running || ["queued", "running", "dispatching"].includes(status || ""));
            const chooseReply = (assistant: boolean) => {
              const text = assistant ? turn.reply_text : turn.message;
              if (!text) return;
              const messageId = assistant ? turn.assistant_message_id || "assistant:" + turn.request_id
                : turn.message_id || turn.request_id;
              setReplyTo({ message_id: messageId, text });
              focusComposer();
            };
            const openTopic = (focus?: string) => {
              if (turn.topic) setTopic({ requestId: turn.request_id, revision: turn.topic.revision, focus });
            };
            const jumpToQuote = () => {
              const messageId = turn.reply_anchor?.message_id;
              if (!messageId) return;
              const id = messageId.replace(/^assistant:/, "");
              const original = Array.from(timelineRef.current?.querySelectorAll<HTMLElement>("[data-request-id]") ?? [])
                .find((item) => item.dataset.requestId === id);
              if (!original) return openTopic(messageId);
              const bubble = original.querySelector<HTMLElement>(messageId.startsWith("assistant:") ? ".operator-chat-reply" : ".operator-chat-user");
              if (!bubble) return openTopic(messageId);
              bubble.tabIndex = -1;
              bubble.focus({ preventScroll: true });
              bubble.scrollIntoView?.({ block: "center" });
            };
            const suppressCard = Boolean(
              (turn.sources?.length &&
                ["operation_events", "operation_event"].includes(turn.card?.type || "")) ||
                (turn.memory_updates?.length && turn.card?.type === "memory_change")
            );
            return (
              <article
                key={turn.request_id}
                className="operator-chat-turn"
                data-request-id={turn.request_id}
                data-execution-active={active || status === "failed" ? "true" : "false"}
              >
                {turn.reply_anchor && !turn.assistant_only && (
                  <div className={styles.replyQuote}>
                    {turn.reply_anchor.unavailable ? "引用已不可用" : (
                      <button className={styles.quoteLink} type="button" onClick={jumpToQuote} title="定位原消息">
                        {turn.reply_anchor.text || "回复一条消息"}
                      </button>
                    )}
                  </div>
                )}
                {!turn.assistant_only && (
                  <>
                    <p className="operator-chat-user">{turn.message}</p>
                    <div className={styles.bubbleActions}>
                      <button type="button" onClick={() => chooseReply(false)}>回复消息</button>
                    </div>
                  </>
                )}
                <div className="operator-chat-reply" title={turn.character_name || undefined}>
                  {active ? (
                    <>
                      {!!running?.toolActivities.length && <ToolActivityDisclosure activities={running.toolActivities} defaultOpen />}
                      {running?.partial ? <ChatMarkdown allowLinks={false} text={running.partial} /> :
                        <span className="chat-thinking-stage">
                          <span className="chat-thinking-dot" aria-hidden="true" />
                          <span>{running?.stageText || (status === "dispatching" ? "正在处理操作" : "思考中…")}</span>
                        </span>}
                      {!!running?.memoryUpdates.length && <MemoryUpdatedPill updates={running.memoryUpdates} />}
                    </>
                  ) : <AssistantAnswer turn={turn} />}
                </div>
                <div className={styles.bubbleActions}>
                  {active && status !== "dispatching" && <button type="button" onClick={() => void chat.stopGeneration(turn.request_id)}>停止生成</button>}
                  {turn.topic && !active && (status === "completed" || turn.task_delivery) && !turn.reply_anchor?.unavailable && (
                    <button type="button" onClick={() => openTopic()}>查看话题</button>
                  )}
                  {!active && turn.reply_text && !turn.reply_anchor?.unavailable && status !== "failed" && status !== "cancelled" && (
                    <button type="button" onClick={() => chooseReply(true)}>回复这条答复</button>
                  )}
                  {status === "failed" && turn.execution?.retryable && turn.submission && !turn.reply_anchor?.unavailable && <button type="button" onClick={() => chat.retryTurn(turn)}>重试这条消息</button>}
                </div>
                {turn.card && !suppressCard && (
                  <div className="operator-chat-card">
                    <OperatorChatCards
                      turn={turn}
                      sharedAutomation={chat.automationStatus}
                      controlsPending={controlsPending}
                      onControlsPendingChange={setControlsPending}
                      onReflectAutomation={chat.reflectAutomation}
                      onOpenTask={(taskId) => {
                        setDrawerSection("activity");
                        setSelectedTaskId(taskId);
                        setDrawerOpen(true);
                      }}
                      onOpenArtifact={chat.rememberOpenedArtifact}
                      onChatChanged={() => void chat.refresh()}
                    />
                  </div>
                )}
              </article>
            );
          })}

        </div>
      </div>

      <form
        ref={formRef}
        id="operator-chat-form"
        className="operator-chat-compose"
        onSubmit={handleSubmit}
      >
        {replyTo && (
          <div className={styles.replyQuote}>
            <span>回复：{replyTo.text}</span>
            <button type="button" aria-label="取消引用" onClick={() => setReplyTo(null)}>×</button>
          </div>
        )}
        <fieldset
          id="operator-chat-video-fields"
          className="operator-chat-video-fields"
          hidden={!showVideoFields}
          disabled={chat.pending || !showVideoFields}
        >
          <legend>指定视频</legend>
          <label>
            视频 BV 号或链接
            <input
              ref={videoIdRef}
              id="operator-chat-video-id"
              required={videoMode || videoRanges.length > 0}
              placeholder="BV… 或视频链接"
              value={videoId}
              onChange={(event) => setVideoId(event.target.value)}
            />
          </label>
          <div id="operator-chat-video-ranges">
            {videoRanges.map((row) => (
              <div key={row.id} data-range-id={row.id} className="operator-chat-range">
                <label>
                  分 P
                  <input
                    type="number"
                    name="part"
                    min={1}
                    step={1}
                    required
                    value={row.part}
                    onChange={(event) => updateVideoRangeField(row.id, "part", event.target.value)}
                  />
                </label>
                <label>
                  起点（秒）
                  <input
                    type="number"
                    name="start"
                    min={0}
                    step="any"
                    required
                    value={row.start}
                    onChange={(event) => updateVideoRangeField(row.id, "start", event.target.value)}
                  />
                </label>
                <label>
                  终点（秒）
                  <input
                    type="number"
                    name="end"
                    min={0}
                    step="any"
                    required
                    value={row.end}
                    onChange={(event) => updateVideoRangeField(row.id, "end", event.target.value)}
                  />
                </label>
                <button type="button" onClick={() => removeVideoRangeRow(row.id)}>
                  移除
                </button>
              </div>
            ))}
          </div>
          <div className="actions">
            <button
              id="operator-chat-add-range"
              type="button"
              disabled={chat.pending}
              onClick={addVideoRangeRow}
            >
              限定分 P 和时段
            </button>
          </div>
        </fieldset>

        <span
          id="operator-chat-status"
          className={
            chat.statusMessage.isError
              ? "operator-chat-status operator-chat-status-error"
              : "operator-chat-status"
          }
          role="status"
        >
          {chat.statusMessage.text}
          {chat.statusMessage.canRetry && (
            <>
              {" "}
              <button
                type="button"
                className="quiet operator-chat-retry"
                onClick={chat.retryLast}
              >
                重试
              </button>
            </>
          )}
        </span>
        <span id="operator-chat-progress" className="operator-chat-sr-only" role="status">
          {chat.progressText}
        </span>

        <div className="operator-chat-pill">
          <div
            ref={shortcutsPopupRef}
            id="operator-chat-shortcuts"
            className="operator-chat-popup"
            onKeyDown={(event) => {
              if (openMenu === "shortcuts") {
                focusMenuButtonByKey(
                  shortcutsPanelRef.current,
                  event,
                  () => setOpenMenu(null),
                  shortcutsToggleRef.current
                );
              }
            }}
          >
            <button
              ref={shortcutsToggleRef}
              id="operator-chat-shortcuts-toggle"
              className="operator-chat-icon"
              type="button"
              aria-label="对话快捷操作"
              aria-expanded={openMenu === "shortcuts"}
              aria-controls="operator-chat-shortcuts-panel"
              disabled={chat.pending}
              onClick={() => {
                if (modelDetailsRef.current) modelDetailsRef.current.open = false;
                setOpenMenu((prev) => (prev === "shortcuts" ? null : "shortcuts"));
              }}
            >
              <span aria-hidden="true">+</span>
            </button>
            <div
              ref={shortcutsPanelRef}
              id="operator-chat-shortcuts-panel"
              className="operator-chat-menu operator-chat-menu-up"
              hidden={openMenu !== "shortcuts"}
            >
              <button type="button" data-chat-action="agent_task" onClick={() => handleShortcutClick("agent_task")}>
                交办任务
              </button>
              <button type="button" data-chat-action="dynamic" onClick={() => handleShortcutClick("dynamic")}>
                写动态
              </button>
              <button type="button" data-chat-action="browse" onClick={() => handleShortcutClick("browse")}>
                刷视频
              </button>
              <button type="button" data-chat-action="full_video" onClick={() => handleShortcutClick("full_video")}>
                看完整视频
              </button>
              <button
                type="button"
                data-chat-action="public_experiences"
                onClick={() => handleShortcutClick("public_experiences")}
              >
                公开经历
              </button>
              <button
                type="button"
                data-chat-action="video_activity"
                onClick={() => handleShortcutClick("video_activity")}
              >
                今日观看
              </button>
              <button
                type="button"
                data-chat-action="toggle_operations"
                disabled={quickOpsDisabled}
                onClick={() => handleShortcutClick("toggle_operations")}
              >
                {quickOpsLabel}
              </button>
              <button
                type="button"
                data-chat-action="operation_control"
                onClick={() => handleShortcutClick("operation_control")}
              >
                自主运营设置
              </button>
              <button type="button" data-chat-action="live_status" onClick={() => handleShortcutClick("live_status")}>
                直播状态
              </button>
              <button type="button" data-chat-action="clock" onClick={() => handleShortcutClick("clock")}>
                当前时间
              </button>
              <button type="button" data-chat-action="activity" onClick={() => handleShortcutClick("activity")}>
                运营动态
              </button>
            </div>
          </div>

          <ReasoningControls compact onSavingChange={setReasoningSaving} />

          <button
            id="operator-chat-clear-action"
            className="operator-chat-selected-action"
            type="button"
            hidden={!currentShortcut}
            disabled={chat.pending}
            aria-label={currentShortcut ? `取消${currentShortcut.label}快捷操作` : undefined}
            onClick={() => {
              if (!chat.pending) {
                selectAction(null);
                focusComposer(null);
              }
            }}
          >
            {currentShortcut ? `${currentShortcut.label} ×` : ""}
          </button>

          <label
            id="operator-chat-input-label"
            className="operator-chat-sr-only"
            htmlFor="operator-chat-input"
            hidden={videoMode}
          >
            发消息
          </label>
          <textarea
            ref={inputRef}
            id="operator-chat-input"
            rows={1}
            placeholder={currentShortcut?.placeholder || DEFAULT_INPUT_PLACEHOLDER}
            hidden={videoMode}
            disabled={videoMode}
            value={inputValue}
            onChange={(event) => setInputValue(event.target.value)}
            onKeyDown={handleComposerKeyDown}
          />
          <button
            className="operator-chat-icon operator-chat-send"
            id="operator-chat-send"
            type="submit"
            aria-label={videoMode ? "安排只读取材" : "发送"}
            data-generating="false"
            disabled={reasoningSaving || !hasComposerInput}
          >
            <span className="operator-chat-arrow" aria-hidden="true" />
            <span className="operator-chat-stop" aria-hidden="true" />
          </button>
        </div>
      </form>
        </div>

        {activeTopic && (
          <ChatTopicDialog
            selection={activeTopic}
            character={chat.characterTitle}
            onClose={() => setTopic(undefined)}
            onContinue={(target) => {
              setTopic(undefined);
              setReplyTo(target);
              focusComposer();
            }}
          />
        )}
        {drawerOpen && (
          <Suspense fallback={<aside id="chat-activity" className="chat-activity" role="status">正在加载任务与权限…</aside>}>
            <TaskActivityDrawer
              open={drawerOpen}
              section={drawerSection}
              selectedTaskId={selectedTaskId}
              onSelectView={(taskId, sec) => {
                setSelectedTaskId(taskId);
                if (sec) setDrawerSection(sec);
              }}
              onClose={(restoreFocus) => {
                setDrawerOpen(false);
                if (routeTaskId) window.location.hash = "#chat";
                if (restoreFocus) {
                  activityToggleRef.current?.focus({ preventScroll: true });
                }
              }}
              onArtifactOpened={chat.rememberOpenedArtifact}
              onAttentionChanged={() => void chat.refreshAttention()}
              onChatChanged={() => void chat.refresh()}
            />
          </Suspense>
        )}
      </div>

      <TemporaryChatDialog open={tempChatOpen} onClose={() => setTempChatOpen(false)} />
    </section>
  );
}
