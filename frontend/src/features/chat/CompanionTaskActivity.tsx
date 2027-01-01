import { TASK_STATES } from "./taskStates";
import styles from "./Companion.module.css";

export interface CompanionTask {
  id: string;
  goal: string;
  revision: number;
  status: string;
  attention: boolean;
}

export interface CompanionTaskSnapshot {
  account_id: string;
  character_id: string;
  character_version: number;
  tasks: CompanionTask[];
}

export function readCompanionTaskSnapshot(data: unknown): CompanionTaskSnapshot | null {
  if (!data || typeof data !== "object") return null;
  const value = data as Partial<CompanionTaskSnapshot>;
  if (typeof value.account_id !== "string" || typeof value.character_id !== "string" ||
      typeof value.character_version !== "number" || !Array.isArray(value.tasks)) return null;
  return {
    account_id: value.account_id, character_id: value.character_id, character_version: value.character_version,
    tasks: value.tasks.filter((task) => task && typeof task.id === "string" && typeof task.goal === "string"
      && typeof task.revision === "number" && Object.hasOwn(TASK_STATES, task.status)
      && typeof task.attention === "boolean"),
  };
}

export function CompanionTaskActivity({ tasks }: { tasks: CompanionTask[] }) {
  if (!tasks.length) return null;
  const priority = ["awaiting_approval", "needs_input", "failed", "running", "waiting", "queued", "scheduled", "paused", "completed", "cancelled"];
  const counts = priority.flatMap((status) => {
    const label = TASK_STATES[status];
    const count = tasks.filter((task) => task.status === status).length;
    return count ? [`${count} ${label}`] : [];
  });
  return (
    <details className={styles.petTasks} data-testid="companion-task-activity">
      <summary title={counts.join(" · ")}>任务 · {counts.join(" · ")}</summary>
      <ul aria-label="宠物当前任务">
        {tasks.map((task) => (
          <li key={task.id}>
            <a href={`#chat/task/${encodeURIComponent(task.id)}`}>
              <span>{task.goal}</span>
              <small>{TASK_STATES[task.status]}</small>
            </a>
          </li>
        ))}
      </ul>
    </details>
  );
}
