import { createContext, useContext } from 'react';
import type { AttachedFile, Chat, ChatSummary, Download, EngineChoice, EngineState, Hardware, LocalModel, Message, PictureStage, Step, Workspace } from '@/types';

/** The reply being written, or the one that just failed. */
export interface LiveReply {
  chatId: number;
  text: string;
  thinking: string;
  /** What the model has done in the workspace so far. */
  steps?: Step[];
  error: string | null;
  running: boolean;
  /** From 0 to 1 while the chat is being shortened. */
  shortening?: number | null;
  /** How far a picture is, when that is what gets made. */
  picture?: { stage: PictureStage; progress: number | null };
}

/** A message that couldn't be sent, such as when the model didn't load. */
export interface Unsent {
  chatId: number;
  text: string;
  files: AttachedFile[];
  /** Whether it asked for a picture. */
  picture?: boolean;
}

export interface AppState {
  chats: Chat[];
  models: LocalModel[];
  hardware: Hardware | null;
  engine: EngineState | null;
  downloads: Download[];
  offline: boolean;

  messages: Record<number, Message[]>;
  /** Where each chat was shortened for the model. */
  summaries: Record<number, ChatSummary[]>;
  /** The workspace of each chat that was opened, with the changes that wait. */
  workspaces: Record<number, Workspace>;
  live: LiveReply | null;
  unsent: Unsent | null;

  refreshChats: () => Promise<void>;
  refreshModels: () => Promise<void>;
  /** Measure again, since other apps may have taken or freed graphics memory. */
  refreshHardware: () => Promise<void>;
  refreshDownloads: () => Promise<void>;
  loadModel: (id: string, context?: number) => Promise<void>;
  /** The model that writes the next reply in a chat, or in a new one. */
  modelOf: (chatId: number | null) => string | null;
  /** Use another model, and keep it for this chat. */
  chooseModel: (chatId: number | null, id: string) => Promise<void>;
  /** Stop another app or a job that is using the graphics card. */
  stopOtherUse: () => Promise<void>;
  unloadModel: () => Promise<void>;
  /** Set up or update the engine, and change what it runs models on. */
  installEngine: (wanted?: EngineChoice) => Promise<void>;

  openChat: (id: number) => Promise<void>;
  createChat: () => Promise<Chat>;
  updateChat: (id: number, changes: Partial<Pick<Chat, 'title' | 'pinned' | 'folder_id' | 'system_prompt'>>) => Promise<void>;
  deleteChat: (id: number) => Promise<void>;
  /** Send a message, or write the last reply again when there is no content. Returns false if sending failed before the message arrived. */
  reply: (
    chatId: number,
    content?: string,
    replaceFrom?: number,
    files?: AttachedFile[],
  ) => Promise<boolean>;
  /**
   * Make a picture of a new message, or the last one again when there is no content. A
   * description goes to the image app as it is, and `style` is the id of a style or empty.
   */
  makePicture: (
    chatId: number,
    content?: string,
    replaceFrom?: number,
    description?: string,
    style?: string,
  ) => Promise<boolean>;
  /** Load another model and write the last reply again with it. */
  retryWith: (chatId: number, model: string) => Promise<void>;
  /** Go on with the last reply where it stopped. */
  continueReply: (chatId: number) => Promise<void>;
  /** Change what the model said. */
  editReply: (chatId: number, messageId: number, content: string) => Promise<void>;
  /** Show another version of a reply, counted from 0. */
  chooseVersion: (chatId: number, messageId: number, version: number) => Promise<void>;
  /** Copy a chat up to a message, or all of it. */
  copyChat: (chatId: number, until?: number) => Promise<Chat>;
  /** Sum up everything but the last question and its answer. */
  shorten: (chatId: number) => Promise<void>;
  /** Change what the model sees in place of older messages, or undo that with null. */
  updateSummary: (chatId: number, id: number, text: string | null) => Promise<void>;
  /** Let the model work in a folder, or in none. */
  chooseWorkspace: (chatId: number, path: string | null) => Promise<void>;
  /** Write a proposed change to the disk, drop it, or undo one that was written. */
  decideChange: (chatId: number, id: number, action: 'keep' | 'discard' | 'undo') => Promise<void>;
  /** Load the model of a chat, or of a new one, unless it is loaded. Returns its id. */
  ensureModel: (chatId: number | null, wanted?: string) => Promise<string>;
  stop: () => void;
}

export const AppContext = createContext<AppState | null>(null);

export function useApp(): AppState {
  const state = useContext(AppContext);
  if (!state) throw new Error('useApp needs an AppProvider');
  return state;
}
