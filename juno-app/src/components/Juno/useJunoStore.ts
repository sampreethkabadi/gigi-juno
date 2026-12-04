import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ConfirmMode,
  GestureDefs,
  HearEntry,
  MicHw,
  MicLevel,
  Supply,
  JunoFace,
  JunoLogEntry,
  JunoState,
} from './junoProtocol';

const STORAGE_KEY = 'juno_console_v1';

interface Persisted {
  log: JunoLogEntry[];
  streak: number;
  mode: ConfirmMode;
  face: JunoFace;
  demoTiming: boolean;
}

const DEFAULTS: Persisted = {
  log: [],
  streak: 0,
  mode: 'voice',
  face: 'pup',
  demoTiming: true,
};

function loadPersisted(): Persisted {
  try {
    if (typeof localStorage === 'undefined') return DEFAULTS;
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULTS;
    return { ...DEFAULTS, ...JSON.parse(raw) };
  } catch {
    return DEFAULTS;
  }
}

function savePersisted(p: Persisted) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(p));
    }
  } catch {
    // storage can be unavailable (private window); the console still works
  }
}

export interface MicInfo {
  mode: string;
  detail: string;
  level: number | null;
  last: string;
  missing: string[];
  device: string;
  rate: number;
  gain: number | null;
  minConf: number | null;
  highpass: boolean | null;
  overflows: number;
  error: string;
  allWords: boolean;
  notice: string;
}

const TRANSCRIPT_MAX = 300;

export interface JunoAlert {
  message: string;
  time: string;
}

export interface JunoStore {
  state: JunoState;
  prompts: number;
  dose: string;
  lastHeard: string | null;
  running: boolean;
  ready: boolean;
  log: JunoLogEntry[];
  streak: number;
  mode: ConfirmMode;
  face: JunoFace;
  demoTiming: boolean;
  alert: JunoAlert | null;
  photoB64: string | null;
  testPhotoB64: string | null;
  gestures: GestureDefs | null;
  gestureDefaults: GestureDefs | null;
  lastError: string | null;
  lastSaved: string | null;
  supply: Supply | null;
  mic: MicInfo | null;
  transcript: HearEntry[];
  partial: { robot: string; open: string };
  micLevel: MicLevel | null;
  clipUrl: string | null;
  clipProgress: number | null; // 0..1 while a recording is arriving
  micHw: MicHw | null;
  addHear: (e: Omit<HearEntry, 'id' | 'at'> & { at?: number }) => void;
  clearTranscript: () => void;
  childName: string;
  home: boolean;
  voiceBoost: number;
  confirmLocal: (id: string) => void;
  handleEvent: (msg: any) => void;
  observeDaemon: (msg: any) => void;
  setLocalState: (s: JunoState) => void;
  setMode: (m: ConfirmMode) => void;
  setFace: (f: JunoFace) => void;
  setDemoTiming: (v: boolean) => void;
  dismissAlert: () => void;
  clearLog: () => void;
  loadSampleData: () => void;
}

function toEntry(msg: any): JunoLogEntry {
  return {
    id: String(msg.id || newId()),
    time: msg.time || new Date().toISOString(),
    dose: msg.dose || 'dose',
    result: msg.result === 'confirmed' ? 'confirmed' : 'not_confirmed',
    mode: msg.mode || 'voice',
    prompts: typeof msg.prompts === 'number' ? msg.prompts : 0,
    photo: !!msg.photo,
    parent_confirmed: !!msg.parent_confirmed,
  };
}

let idCounter = 0;
const newId = () => `${Date.now()}-${idCounter++}`;

export function useJunoStore(): JunoStore {
  const initial = loadPersisted();
  const [state, setState] = useState<JunoState>('idle');
  const [prompts, setPrompts] = useState(0);
  const [dose, setDose] = useState('morning');
  const [lastHeard, setLastHeard] = useState<string | null>(null);
  const [log, setLog] = useState<JunoLogEntry[]>(initial.log);
  const [streak, setStreak] = useState(initial.streak);
  const [mode, setMode] = useState<ConfirmMode>(initial.mode);
  const [face, setFace] = useState<JunoFace>(initial.face);
  const [demoTiming, setDemoTiming] = useState(initial.demoTiming);
  const [alert, setAlert] = useState<JunoAlert | null>(null);
  const [photoB64, setPhotoB64] = useState<string | null>(null);
  const [testPhotoB64, setTestPhotoB64] = useState<string | null>(null);
  const [gestures, setGestures] = useState<GestureDefs | null>(null);
  const [gestureDefaults, setGestureDefaults] = useState<GestureDefs | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [lastSaved, setLastSaved] = useState<string | null>(null);
  const [supply, setSupply] = useState<Supply | null>(null);
  const [mic, setMic] = useState<MicInfo | null>(null);
  const [transcript, setTranscript] = useState<HearEntry[]>([]);
  const [partial, setPartial] = useState({ robot: '', open: '' });
  const [micLevel, setMicLevel] = useState<MicLevel | null>(null);
  const [clipUrl, setClipUrl] = useState<string | null>(null);
  const [clipProgress, setClipProgress] = useState<number | null>(null);
  const [micHw, setMicHw] = useState<MicHw | null>(null);
  const clipParts = useRef<{ id: string; parts: string[] } | null>(null);

  const addHear = useCallback((e: Omit<HearEntry, 'id' | 'at'> & { at?: number }) => {
    const entry: HearEntry = { ...e, id: newId(), at: e.at ?? Date.now() };
    setTranscript((prev) => [...prev, entry].slice(-TRANSCRIPT_MAX));
  }, []);
  const [childName, setChildName] = useState('');
  const [home, setHome] = useState(false);
  const [voiceBoost, setVoiceBoost] = useState(1);

  useEffect(() => {
    savePersisted({ log, streak, mode, face, demoTiming });
  }, [log, streak, mode, face, demoTiming]);

  // Uses functional updates only, so it is safe to call from listeners that
  // captured an older render (the transport callbacks in App.tsx do this).
  const handleEvent = useCallback((msg: any) => {
    if (msg && msg.status === 'juno_error') {
      // e.g. the reply to "hello" when Juno isn't running on the robot
      if (/not running/i.test(String(msg.message || ''))) {
        setState((prev) => (prev === 'loading' ? prev : 'idle'));
      } else {
        setLastError(String(msg.message || 'Juno error'));
      }
      return;
    }
    if (!msg || msg.status !== 'juno_event') return;
    switch (msg.type) {
      case 'state':
        if (typeof msg.state === 'string') setState(msg.state as JunoState);
        if (typeof msg.prompts === 'number') setPrompts(msg.prompts);
        if (typeof msg.dose === 'string') setDose(msg.dose);
        if (msg.state === 'greet') {
          setPrompts(0);
          setLastHeard(null);
          setPhotoB64(null);
        }
        break;
      case 'ready':
        setState('waiting_window');
        break;
      case 'heard':
        if (typeof msg.word === 'string') setLastHeard(msg.word);
        break;
      case 'log':
        setLog((prev) => {
          const entry = toEntry(msg);
          return [entry, ...prev.filter((e) => e.id !== entry.id)];
        });
        break;
      case 'log_full':
        if (Array.isArray(msg.entries)) setLog(msg.entries.map(toEntry).reverse());
        break;
      case 'log_update':
        setLog((prev) => prev.map((e) => (e.id === msg.id ? { ...e, parent_confirmed: !!msg.parent_confirmed } : e)));
        break;
      case 'supply':
        setSupply({
          doses_left: typeof msg.doses_left === 'number' ? msg.doses_left : null,
          per_day: typeof msg.per_day === 'number' ? msg.per_day : 2,
          runs_out: msg.runs_out || null,
          refill_amount: typeof msg.refill_amount === 'number' ? msg.refill_amount : null,
          refilled_at: msg.refilled_at || null,
          last_check: msg.last_check || null,
        });
        break;
      case 'mic':
        setMic({
          mode: String(msg.mode || ''),
          detail: String(msg.detail || ''),
          level: typeof msg.level === 'number' ? msg.level : null,
          last: String(msg.last || ''),
          missing: Array.isArray(msg.missing) ? msg.missing.map(String) : [],
          device: String(msg.device || ''),
          rate: typeof msg.rate === 'number' ? msg.rate : 0,
          gain: typeof msg.gain === 'number' ? msg.gain : null,
          minConf: typeof msg.min_conf === 'number' ? msg.min_conf : null,
          highpass: typeof msg.highpass === 'boolean' ? msg.highpass : null,
          overflows: typeof msg.overflows === 'number' ? msg.overflows : 0,
          error: String(msg.error || ''),
          allWords: !!msg.all_words,
          notice: String(msg.notice || ''),
        });
        break;
      case 'hear': {
        const kind = String(msg.kind || '');
        const text = String(msg.text || '');
        if (kind === 'partial') {
          setPartial((p) => ({ ...p, robot: text }));
        } else if (kind === 'open_partial') {
          setPartial((p) => ({ ...p, open: text }));
        } else if (kind === 'remote') {
          // the laptop already shows its own words; nothing to add
        } else {
          if (kind === 'final' || kind === 'instant' || kind === 'rejected' || kind === 'unk') {
            setPartial((p) => ({ ...p, robot: '' }));
          } else if (kind === 'open') {
            setPartial((p) => ({ ...p, open: '' }));
          }
          addHear({
            src: String(msg.src || 'robot'),
            kind: kind as HearEntry['kind'],
            text,
            words: Array.isArray(msg.words) ? msg.words : undefined,
            minConf: typeof msg.min_conf === 'number' ? msg.min_conf : undefined,
          });
        }
        break;
      }
      case 'mic_level':
        setMicLevel({
          level: Number(msg.level) || 0,
          raw: Number(msg.raw) || 0,
          gain: Number(msg.gain) || 1,
          clip: !!msg.clip,
          muted: !!msg.muted,
          overflows: Number(msg.overflows) || 0,
          at: Date.now(),
        });
        break;
      case 'mic_clip': {
        const id = String(msg.id || '');
        const total = Number(msg.parts) || 1;
        const part = Number(msg.part) || 0;
        if (!clipParts.current || clipParts.current.id !== id) {
          clipParts.current = { id, parts: new Array(total).fill('') };
        }
        clipParts.current.parts[part] = String(msg.data || '');
        const have = clipParts.current.parts.filter(Boolean).length;
        if (have >= total) {
          setClipUrl(`data:audio/wav;base64,${clipParts.current.parts.join('')}`);
          setClipProgress(null);
          clipParts.current = null;
        } else {
          setClipProgress(have / total);
        }
        break;
      }
      case 'mic_notice':
        setMic((m) => (m ? { ...m, allWords: false, notice: String(msg.message || '') } : m));
        break;
      case 'mic_hw':
        setMicHw({
          ok: !!msg.ok,
          card: msg.card ?? null,
          controls: Array.isArray(msg.controls) ? msg.controls : [],
          message: msg.message ? String(msg.message) : undefined,
        });
        break;
      case 'alert':
        setAlert({
          message: msg.message || 'The dose was not confirmed. Juno has gone quiet.',
          time: msg.time || new Date().toISOString(),
        });
        break;
      case 'streak':
        if (typeof msg.streak === 'number') setStreak(msg.streak);
        break;
      case 'photo':
        if (typeof msg.jpeg_b64 === 'string') setPhotoB64(msg.jpeg_b64);
        break;
      case 'test_photo':
        if (typeof msg.jpeg_b64 === 'string') setTestPhotoB64(msg.jpeg_b64);
        break;
      case 'gestures':
        if (msg.defs && typeof msg.defs === 'object') setGestures(msg.defs);
        if (msg.defaults && typeof msg.defaults === 'object') setGestureDefaults(msg.defaults);
        break;
      case 'gesture_saved':
        setLastSaved(String(msg.name || ''));
        setLastError(null);
        break;
      case 'error':
        setLastError(String(msg.message || 'Juno reported an error'));
        break;
      case 'config':
        if (msg.mode === 'voice' || msg.mode === 'photo') setMode(msg.mode);
        if (msg.face === 'pup' || msg.face === 'cat' || msg.face === 'bear') setFace(msg.face);
        if (typeof msg.demo_timing === 'boolean') setDemoTiming(msg.demo_timing);
        if (typeof msg.child_name === 'string') setChildName(msg.child_name);
        if (typeof msg.home === 'boolean') setHome(msg.home);
        if (typeof msg.voice_boost === 'number') setVoiceBoost(msg.voice_boost);
        break;
      default:
        break;
    }
  }, [addHear]);

  // Follow the daemon's own lifecycle messages so the console never shows Juno
  // as running when the robot didn't actually start it (or it has ended).
  const observeDaemon = useCallback((msg: any) => {
    if (!msg || typeof msg !== 'object') return;
    const name = String(msg.name || '').toLowerCase();
    const isJuno = name.includes('juno');
    if (msg.status === 'starting' && isJuno) {
      setState('loading');
    } else if (msg.event === 'completed' && isJuno) {
      setState('stopped');
    } else if (msg.status === 'stopped') {
      setState((prev) => (prev === 'idle' ? prev : 'stopped'));
    }
  }, []);

  const loadSampleData = useCallback(() => {
    const day = 24 * 60 * 60 * 1000;
    const now = Date.now();
    const at = (daysAgo: number, hour: number) => {
      const d = new Date(now - daysAgo * day);
      d.setHours(hour, 5, 0, 0);
      return d.toISOString();
    };
    setLog([
      { id: newId(), time: at(0, 8), dose: 'morning', result: 'confirmed', mode: 'camera', prompts: 1, photo: true },
      { id: newId(), time: at(1, 20), dose: 'bedtime', result: 'confirmed', mode: 'voice', prompts: 2 },
      { id: newId(), time: at(1, 8), dose: 'morning', result: 'not_confirmed', mode: 'voice', prompts: 2 },
      { id: newId(), time: at(2, 20), dose: 'bedtime', result: 'confirmed', mode: 'voice', prompts: 1, parent_confirmed: true },
      { id: newId(), time: at(2, 8), dose: 'morning', result: 'confirmed', mode: 'camera', prompts: 1 },
    ]);
    setStreak(2);
    const runs = new Date(now + 6 * day);
    setSupply({
      doses_left: 13,
      per_day: 2,
      runs_out: `${runs.getFullYear()}-${String(runs.getMonth() + 1).padStart(2, '0')}-${String(runs.getDate()).padStart(2, '0')}`,
      refill_amount: 20,
      refilled_at: at(4, 9),
      last_check: { time: at(0, 9), counted: 14, expected: 13, diff: 1 },
    });
    setAlert({ message: 'Morning dose not confirmed after two calm prompts. Juno has gone quiet.', time: at(1, 8) });
  }, []);

  return {
    state,
    prompts,
    dose,
    lastHeard,
    running: state !== 'idle' && state !== 'stopped',
    ready: state === 'waiting_window' || state === 'done',
    log,
    streak,
    mode,
    face,
    demoTiming,
    alert,
    photoB64,
    testPhotoB64,
    gestures,
    gestureDefaults,
    lastError,
    lastSaved,
    supply,
    mic,
    transcript,
    partial,
    micLevel,
    clipUrl,
    clipProgress,
    micHw,
    addHear,
    clearTranscript: () => {
      setTranscript([]);
      setPartial({ robot: '', open: '' });
    },
    childName,
    home,
    voiceBoost,
    confirmLocal: (id: string) =>
      setLog((prev) => prev.map((e) => (e.id === id ? { ...e, parent_confirmed: true } : e))),
    handleEvent,
    observeDaemon,
    setLocalState: setState,
    setMode,
    setFace,
    setDemoTiming,
    dismissAlert: () => setAlert(null),
    clearLog: () => {
      setLog([]);
      setStreak(0);
      setAlert(null);
      setSupply(null);
    },
    loadSampleData,
  };
}
