export type QueueAction =
  | "checkin"
  | "checkout"
  | "pause"
  | "resume"
  | "outcome";
export const queueActionLabels: Record<string, string> = {
  login: "Sessão aberta",
  logout: "Sessão encerrada",
  checkin: "Check-in",
  checkout: "Check-out",
  pause: "Pausa",
  resume: "Retorno da pausa",
  sale: "Venda",
  lost: "Atendimento sem venda",
  outcome: "Atendimento registrado",
  override: "Alteração da vez",
  revert: "Ação desfeita",
  config: "Configuração alterada",
  reset: "Fila reiniciada",
};

export type QueueReason = {
  id: string;
  label: string;
  success: boolean;
  note_mode: "disabled" | "optional" | "required";
  note_label: string;
  rotation: "keep_position" | "move_end" | null;
};

export type QueueConfig = {
  strategy: "fifo" | "round_robin";
  pause_behavior: "resume_position" | "move_end";
  reset_hour: number;
  sale_behavior: "keep_position" | "move_end";
  lost_behavior: "keep_position" | "move_end";
  lost_reasons: string[];
  reasons: QueueReason[];
  floor_enabled: boolean;
  in_attendance_terminal: boolean;
  version: number;
};

export type QueueSeller = {
  subject: string;
  name: string;
  last_event_id: string | null;
};
export type QueueParticipant = QueueSeller & {
  id: string;
  status: "waiting" | "paused";
  position: number;
};
export type FloorState = {
  store_name: string;
  timezone: string;
  day: string;
  people: QueueParticipant[];
  operator: string | null;
  own_subject: string | null;
  floor_enabled: boolean;
  reasons: QueueReason[];
  config_version: number;
  roster: QueueSeller[];
  undo: { id: string; action: string; name: string; label?: string } | null;
};

export type QueueHistoryEvent = {
  id: string;
  action: string;
  subject?: string;
  created_at: string;
  data: {
    name?: string;
    actor?: string;
    actor_name?: string;
    channel?: "floor" | "terminal" | "admin" | "system";
    reason?: string;
    note?: string;
    outcome?: { label: string; success: boolean };
    reverts_action?: string;
    before?: Partial<QueueConfig>;
    after?: Partial<QueueConfig>;
    affected?: { name: string }[];
  };
};

export type QueueMetrics = {
  start: string;
  end: string;
  total: number;
  successes: number;
  reasons: { label: string; success: boolean; count: number }[];
};
