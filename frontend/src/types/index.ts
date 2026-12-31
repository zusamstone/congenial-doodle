export type Fit = 'gpu' | 'partial' | 'cpu' | 'too_big' | 'unknown';

/** How a model would run on this PC. Memory is in bytes, and the share is from 0 to 1. */
export interface Estimate {
  fit: Fit;
  gpu_memory: number;
  ram_memory: number;
  gpu_share: number;
  /** Whether a split chosen by hand asks too much of the graphics card. */
  over_gpu?: boolean;
}

/** What the person chose for one model. Null is decided for them. */
export interface ModelChoices {
  context: number | null;
  gpu_layers: number | null;
  /** Whether the conversation cache holds 8-bit numbers in place of 16-bit ones. */
  small_cache: boolean | null;
  /** False leaves out the part of the model that sees pictures. */
  pictures: boolean | null;
  temperature: number | null;
  thinking: 'off' | 'brief' | 'long' | null;
  max_tokens: number | null;
  top_p: number | null;
  top_k: number | null;
  min_p: number | null;
  repeat_penalty: number | null;
  seed: number | null;
  stop: string[] | null;
}

/** A model's settings, and the memory it needs with them. */
export interface ModelSettingsInfo {
  /** Where the model's file is on the disk. */
  path?: string;
  chosen: ModelChoices;
  defaults: { context: number; temperature: number; top_p: number };
  estimate: Estimate;
  warning: string | null;
  /** Null when there is no graphics card to put layers on. */
  layers: number | null;
  max_context: number | null;
  sees_pictures?: boolean;
}

/** How replies in one chat are written. Null follows the model's settings. */
export interface ReplyStyle {
  temperature: number | null;
  thinking: ModelChoices['thinking'];
  max_tokens: number | null;
}

export interface Folder {
  id: number;
  name: string;
}

export interface Chat {
  id: number;
  title: string;
  pinned: boolean;
  folder_id: number | null;
  model: string | null;
  system_prompt: string | null;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  thinking_content: string | null;
  tokens: number | null;
  extra: {
    model?: string;
    tokens_per_second?: number | null;
    /** How many older messages the model couldn't look back on. */
    left_out?: number;
    /** Whether the reply ended because it reached the length limit. */
    cut?: boolean;
    /** How many tokens the conversation took, with this reply. */
    context_used?: number | null;
    /** Files attached to the person's message. */
    files?: { name: string; picture?: boolean }[];
    edited?: boolean;
    /** How many versions of this reply there are, and which one this is, from 0. */
    versions?: number;
    version?: number;
    /** Names of files that were too long, so the model saw parts of them. */
    partly_read?: string[];
    /** The image app that made the picture in this reply. */
    made_with?: string;
  } | null;
  created_at: string;
}

/** What the model sees in place of every message up to and including `until`. */
export interface ChatSummary {
  id: number;
  until: number;
  text: string;
  created_at: string;
}

/** A file that goes along with a message: its text, or a picture as a data URL. */
export interface AttachedFile {
  name: string;
  text?: string;
  picture?: string;
  /** Roughly how much of the conversation length it takes. */
  tokens: number;
}

/** What happens on the way to a picture. */
export type PictureStage = 'describing' | 'making_room' | 'making';

export type ReplyEvent =
  | { type: 'user'; title: string; message: Message | null }
  | { type: 'text' | 'thinking'; text: string }
  | { type: 'picture'; stage: PictureStage; progress: number | null }
  | { type: 'shortening'; progress: number }
  | { type: 'shortened'; summary: ChatSummary }
  | { type: 'done'; message: Message | null }
  | { type: 'error'; error: string };

export type EngineChoice = 'auto' | 'Vulkan' | 'CPU';

export interface CardUse {
  kind: 'chat' | 'app' | 'job';
  label: string;
  /** The model that another app asked for. */
  model: string | null;
}

export interface EngineState {
  status: 'idle' | 'installing' | 'loading' | 'ready' | 'error';
  model: string | null;
  context: number | null;
  error: string | null;
  /** What the loaded model really takes, as the engine measured it. */
  memory: { gpu: number; ram: number; gpu_layers: number; layers: number } | null;
  received: number;
  total: number;
  installed: boolean;
  version: string | null;
  backend: string | null;
  /** What the person chose to run models on. */
  wanted?: EngineChoice;
  /** Whether the model runs on the processor although this PC has a graphics card. */
  unused_gpu?: boolean;
  /** Whether the loaded model can look at pictures. */
  sees_pictures?: boolean;
  /** What uses the engine and the graphics card right now. */
  card?: (CardUse & { can_stop: boolean }) | null;
  /** The other apps and jobs that wait for their turn. */
  waiting?: CardUse[];
  /** Why the best engine for this PC can't use its graphics card. */
  problem?: string | null;
}

/** How pictures are made. Null is decided by the app. */
export interface ImageSettings {
  url: string | null;
  /** Empty for the one that is chosen in the image app. */
  model: string;
  width: number | null;
  height: number | null;
  steps: number | null;
  guidance: number | null;
  /** Goes along with every description. */
  style: string;
  /** What pictures shouldn't have. */
  avoid: string;
  /** Whether the chat model writes the description. */
  describe: boolean;
  make_room: boolean;
}

/** Whether pictures can be made right now, and with what. */
export interface ImageAppState {
  connected: boolean;
  name: string | null;
  problem: string | null;
  /** What went wrong when it gave the graphics card back. */
  note: string | null;
  models: string[];
  takes_workflows: boolean;
  has_workflow: boolean;
  recipe: { width: number; height: number; steps: number; guidance: number } | null;
}

export interface Gpu {
  name: string;
  vendor: string;
  vram_total: number;
}

export interface Hardware {
  os: string;
  cpu_name: string;
  cpu_cores: number;
  ram_total: number;
  unified_memory: boolean;
  vram_total: number;
  gpus: Gpu[];
  /** Whether the installed engine turned out not to work with the graphics card. */
  gpu_unusable?: boolean;
  guidance: { gpu_params: number; gpu_size: number; max_params: number; max_size: number };
}

export interface LocalModel extends Estimate {
  id: string;
  name: string;
  quant: string | null;
  size: number;
  params: number | null;
  pictures?: boolean;
  /** Whether the files belong to LM Studio, so only LM Studio deletes them. */
  from_lm_studio?: boolean;
  /** Where the file is on the disk. */
  path?: string;
  /** The folder with models that it is in. */
  folder?: string;
}

/** What a model was trained to do. Only the details of a model know about sound. */
export type Ability = 'reasoning' | 'tools' | 'pictures' | 'sound';

export type HubSort = 'trending' | 'downloads' | 'likes' | 'updated' | 'created';

export interface HubModel extends Estimate {
  id: string;
  author: string;
  name: string;
  downloads: number;
  likes: number;
  updated_at: string | null;
  created_at: string | null;
  gated: boolean;
  abilities: Ability[];
  /** Trained to lose less quality when it is compressed. */
  qat?: boolean;
  architecture: string | null;
  context_length: number | null;
  params: number | null;
  typical_size: number | null;
}

export interface Variant extends Estimate {
  name: string;
  quant: string | null;
  size: number;
  files: { path: string }[];
  recommended: boolean;
}

export interface HubModelDetails extends HubModel {
  license: string | null;
  url: string;
  variants: Variant[];
}

export interface Download {
  id: string;
  repo_id: string;
  variant: string;
  status: 'queued' | 'downloading' | 'verifying' | 'done' | 'error' | 'paused';
  error: string | null;
  received: number;
  total: number;
  speed: number;
}

export interface ModelFolder {
  path: string;
  main: boolean;
  /** Whether new models go here. */
  downloads: boolean;
  /** False when its drive isn't connected, for example. */
  found: boolean;
  /** Free space in bytes, or null when the folder isn't found. */
  free: number | null;
}

export interface Settings {
  /** The main folder. Null for the default. */
  models_dir: string | null;
  /** Other folders with models. */
  model_folders?: string[];
  /** Which of model_folders gets new models. Null for the main folder. */
  download_dir?: string | null;
  /** The main folder and model_folders. */
  folders?: ModelFolder[];
  models_path: string;
  context: number;
  system_prompt: string;
  temperature: number;
  top_p: number;
  /** Minutes, or null to keep models loaded. */
  unload_after: number | null;
  other_apps: boolean;
  images?: ImageSettings;
  lm_studio?: boolean;
  /** LM Studio's models folder. Null when it isn't on this PC, or is the models folder. */
  lm_studio_path?: string | null;
  compact: boolean;
  compact_share: number;
  /** Null when the share decides. */
  compact_tokens: number | null;
  compact_prompt: string;
  default_compact_prompt: string;
  /** Whether a Hugging Face token is configured (in settings or .env). */
  has_hf_token?: boolean;
  /** Whether the active Hugging Face token comes from .env rather than app settings. */
  hf_token_from_env?: boolean;
  /** Write-only when updating via PATCH /api/system/settings. Never returned by GET. */
  hf_token?: string;
}
