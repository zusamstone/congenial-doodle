import { AudioLines, Brain, Eye, Wrench, type LucideIcon } from 'lucide-react';
import type { Ability } from '@/types';

interface AbilityInfo {
  value: Ability;
  /** On a filter button */
  label: string;
  /** On a model in the results */
  short: string;
  icon: LucideIcon;
  /** Whether chats in this app can use it today. Update this when that changes. */
  works: boolean;
  /** What that means for the person, in the details of a model */
  about: string;
  /** Whether search results know about it, so that they can be filtered by it */
  searchable: boolean;
}

/** What models can do. The backend finds out in `hub/abilities.py`. */
export const ABILITIES: AbilityInfo[] = [
  {
    value: 'pictures', label: 'Sees pictures', short: 'Pictures', icon: Eye, works: true, searchable: true,
    about: 'Attach a picture to a message and ask about it.',
  },
  {
    value: 'reasoning', label: 'Thinks first', short: 'Thinking', icon: Brain, works: true, searchable: true,
    about: 'Works through a question before it answers. That is slower, but better for hard questions.',
  },
  {
    value: 'tools', label: 'Uses tools', short: 'Tools', icon: Wrench, works: true, searchable: true,
    about:
      'Trained to use tools. In a chat with a workspace, it can read your files and propose changes. Other apps that use your models can give it other tools.',
  },
  {
    value: 'sound', label: 'Hears sound', short: 'Sound', icon: AudioLines, works: false, searchable: false,
    about: "Trained to listen to recordings. This app can't send it any yet.",
  },
];
