export type Fit = 'gpu' | 'partial' | 'cpu' | 'too_big' | 'unknown';

/** How a model would run on this PC. Memory is in bytes, and the share is from 0 to 1. */
export interface Estimate {
  fit: Fit;
  gpu_memory: number;
  ram_memory: number;
  gpu_share: number;
  /** Whether a split chosen by hand asks too much of the graphics card. */
  over_gpu?: boolean;
  /** Whether only the model's experts wait in system memory, which costs less speed. */
  experts_in_ram?: boolean;
}

/** What the person chose for one model. Null is decided for them. */
export interface ModelChoices {
  context: number | null;
  gpu_layers: number | null;
  /** Whether the conversation cache holds 8-bit numbers in place of 16-bit ones. */
  small_cache: boolean | null;
  /** False leaves out the part of the model that sees pictures. */
  pictures: boolean | null;
  /** Whether the engine keeps the experts that are used most on the graphics card. */
  expert_cache: boolean | null;
  /** GB to leave free on the graphics card. Null is the usual 1 GB. */
  gpu_free?: number | null;
  /** Whether a helper guesses the next words, and the model checks them. */
  guess_ahead?: boolean | null;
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
  /** What applies where nothing was chosen: the maker's advice, or else the usual settings. */
  defaults: { context: number; temperature: number; top_p: number; top_k?: number; min_p?: number; repeat_penalty?: number };
  /** The settings that the model's maker put in its file. */
  recommended?: Partial<Record<'temperature' | 'top_p' | 'top_k' | 'min_p' | 'repeat_penalty', number>>;
  /** False when the file doesn't say how to format a chat. Null when it can't be read. */
  chat_format?: boolean | null;
  estimate: Estimate;
  warning: string | null;
  /** Null when there is no graphics card to put layers on. */
  layers: number | null;
  max_context: number | null;
  sees_pictures?: boolean;
  /** Whether the model is a mixture of experts, on a PC with a graphics card. */
  has_experts?: boolean;
  /** Whether the model can think before it answers. Null when its file doesn't say. */
  thinks?: boolean | null;
  /** The conversation lengths to choose from, and how the model would run with each. */
  lengths?: { tokens: number; fit: Fit; gpu_share: number }[];
  /** All the memory of the graphics cards, and of the PC. */
  gpu_total?: number;
  ram_total?: number;
  /** What can guess ahead: the model itself, a file beside it, or nothing on this PC. */
  guesser?: 'model' | 'file' | null;
  /** False when the engine is too old to guess ahead. */
  engine_guesses?: boolean;
}

/** A file on Hugging Face that guesses ahead for a model. */
export interface GuessHelper {
  repo_id: string;
  variant: string;
  size: number;
}

/** How fast a model wrote, in tokens per second. */
export interface TestedSpeed {
  speed: number | null;
  guesses: boolean;
  error: string | null;
}

/** How replies in one chat are written. Null follows the model's settings. */
export interface ReplyStyle {
  temperature: number | null;
  thinking: ModelChoices['thinking'];
  max_tokens: number | null;
  top_p?: number | null;
  top_k?: number | null;
  min_p?: number | null;
  repeat_penalty?: number | null;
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
  /** The folder that the model may work in. */
  workspace?: string | null;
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
    /** The style of that picture. */
    style?: { id: string; name: string };
    /** Set on a message that asked for a picture, with the id of its style or none. */
    picture?: { style: string };
    /** What the model did in the workspace for this reply. */
    steps?: Step[];
    /** Why the app ended the reply before the model was done. */
    stopped?: 'steps' | 'stuck';
  } | null;
  created_at: string;
}

/** One use of a tool in a workspace. */
export interface Step {
  tool: string;
  path: string | null;
  ok: boolean;
}

/** A file as the model wants it. Nothing is written until the person keeps it. */
export interface FileChange {
  id: number;
  path: string;
  new: boolean;
  kept: boolean;
  lines: { kind: 'same' | 'added' | 'removed' | 'gap'; text: string }[];
  added: number;
  removed: number;
  /** Whether there are more lines than these. */
  cut: boolean;
  loses_most?: boolean;
}

export interface Workspace {
  path: string | null;
  waiting: FileChange[];
  /** Newest first. */
  kept: FileChange[];
}

export interface WorkspaceCheck {
  tasks: { name: string; passed: boolean }[];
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
export type PictureStage = 'describing' | 'setting_up' | 'making_room' | 'making';

export type ReplyEvent =
  | { type: 'user'; title: string; message: Message | null }
  | { type: 'text' | 'thinking'; text: string }
  | { type: 'picture'; stage: PictureStage; progress: number | null }
  | { type: 'step'; step: Step }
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
  /** False when the loaded model's file doesn't say how to format a chat. */
  chat_format?: boolean | null;
  /** Why the best engine for this PC can't use its graphics card. */
  problem?: string | null;
  /** The name of the engine outside the app that the model in use runs in. */
  outside?: string | null;
}

export type OutsideEngineName = 'ollama' | 'lm_studio' | 'strata' | 'basalt' | 'basalt_ada' | 'other';

/** An engine that the person runs themselves, and what it lets the app do. */
export interface OutsideEngine {
  name: string;
  /** Where it listens unless the person changed that. */
  address: string;
  /** Whether the app can make it give the graphics card back. */
  frees: boolean;
  /** Whether it tells how much memory a model takes. */
  measures: boolean;
  /** The settings of a model or a chat that it obeys, and those it doesn't. */
  takes: string[];
  ignores: string[];
}

/** What an image model understands. */
export type ImageKind = 'sentences' | 'sdxl' | 'phrases' | 'tags' | 'pony' | 'anima';

/** What goes to one kind of image model. */
export interface Wording {
  /** For the chat model, which writes the description. */
  instruction: string;
  /** In front of every description. */
  before: string;
  /** What pictures shouldn't have. */
  avoid: string;
}

export interface ImageStyle {
  id: string;
  name: string;
  /** For models that read lists. */
  words: string;
  /** For models that read sentences. */
  sentence: string;
  avoid: string;
}

/** The instructions and styles as they are now, with the person's changes. */
export interface ImageChoices {
  kinds: Record<ImageKind, Wording>;
  defaults: Record<ImageKind, Wording>;
  styles: ImageStyle[];
  style: string;
}

/** How pictures are made. Null is decided by the app. */
export interface ImageNumbers {
  width: number;
  height: number;
  steps: number;
  guidance: number;
  sampler: string;
  scheduler: string;
}

export interface ImageSettings {
  /** Null for the built-in generator, unless there is an address. */
  source: 'built_in' | 'app' | null;
  /** The id of a model of the built-in generator. Empty for the first one that is there. */
  built_in_model: string;
  url: string | null;
  /** Empty for the one that is chosen in the image app. */
  model: string;
  /** What the person chose for a model, by its name. */
  numbers: Record<string, Partial<ImageNumbers>>;
  /** What kind a model is, by its name, where the app's guess was wrong. */
  kinds: Record<string, ImageKind>;
  /** What the person changed about a kind. */
  wordings: Partial<Record<ImageKind, Partial<Wording>>>;
  /** Null for those that the app starts with. */
  styles: ImageStyle[] | null;
  /** The id of the style that new chats begin with, or empty. */
  style: string;
  /** Whether the chat model writes the description. */
  describe: boolean;
  make_room: boolean;
}

/** Whether pictures can be made right now, and with what. */
export interface ImageAppState {
  connected: boolean;
  /** Whether the app itself makes the pictures. Then connected means that it has a model. */
  built_in?: boolean;
  name: string | null;
  problem: string | null;
  /** What went wrong when it gave the graphics card back. */
  note: string | null;
  models: string[];
  takes_workflows: boolean;
  has_workflow: boolean;
  /** What is used now. Null with an own workflow. */
  recipe: ImageNumbers | null;
  recommended: ImageNumbers | null;
  /** Which models the recommendation is for. Null when the app only has usual values. */
  family: string | null;
  source: string | null;
  /** Whether the source is the maker's own page, and not ComfyUI's example. */
  by_maker: boolean;
  samplers: string[];
  schedulers: string[];
  /** Where the person's workflow is far from what suits its model. */
  differences: string[];
  /** Files that the workflow loads and that are gone. */
  lost: string[];
  /** Models that need more files than their own. */
  separate: {
    model: string;
    family: string;
    missing: { what: string; file: string; folder: string; url: string }[];
  }[];
  /** What the model that will be used understands. */
  reads: { model: string; kind: ImageKind; sure: boolean } | null;
}

/** A model for the built-in image generator, and how it would run on this PC. */
export interface ImageModel {
  id: string;
  name: string;
  about: string;
  /** Null for a file that the person added. */
  license: string | null;
  page: string | null;
  size: number;
  /** Less than the size when another model brought some of its files. */
  to_download: number;
  downloaded: boolean;
  own: boolean;
  /** Why a file that the person added doesn't work. */
  problem: string | null;
  fit: Fit;
  gpu_memory: number;
  ram_memory: number;
}

export interface BuiltInImagesState {
  engine: {
    status: 'idle' | 'installing' | 'error';
    error: string | null;
    received: number;
    total: number;
    installed: boolean;
    backend: string | null;
  };
  models: ImageModel[];
  recommended: string | null;
  /** The id of the model that makes the pictures. */
  chosen: string | null;
  /** Where the person can put files of their own. */
  folder: string;
}

export type ServerRecord = 'off' | 'requests' | 'text';

export interface ServerState {
  running: boolean;
  error: string | null;
  /** What other apps ask right now. */
  current: { id: number; app: string; path: string; model: string | null; waiting: boolean; writing: boolean; seconds: number }[];
  log_path: string;
  log_size: number;
}

/** A request from another app that was recorded. */
export interface ServerLogEntry {
  /** In seconds since 1970. */
  time: number;
  seconds: number;
  app: string;
  path: string;
  model: string | null;
  status: number | null;
  /** Whether it ended before the whole answer was sent. */
  stopped: boolean;
  tokens: number | null;
  error: string | null;
  question?: string;
  answer?: string;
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
  /** The name of the engine outside the app that has this model. */
  outside?: string;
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
  /** Where other apps find the models. */
  server_port: number;
  /** What is kept of their requests: nothing, or with or without what was written. */
  server_log: ServerRecord;
  lm_studio?: boolean;
  /** LM Studio's models folder. Null when it isn't on this PC, or is the models folder. */
  lm_studio_path?: string | null;
  compact: boolean;
  compact_share: number;
  /** Null when the share decides. */
  compact_tokens: number | null;
  compact_prompt: string;
  default_compact_prompt: string;
  /** The engine that the person runs themselves, if they use one. */
  outside_engine?: OutsideEngineName | null;
  /** Its address. Empty for where it usually listens. */
  outside_address?: string;
  has_outside_key?: boolean;
  /** Write-only. Never returned. */
  outside_key?: string;
  outside_engines?: Record<OutsideEngineName, OutsideEngine>;
  /** Whether a Hugging Face token is configured (in settings or .env). */
  has_hf_token?: boolean;
  /** Whether the active Hugging Face token comes from .env rather than app settings. */
  hf_token_from_env?: boolean;
  /** Write-only when updating via PATCH /api/system/settings. Never returned by GET. */
  hf_token?: string;
}
