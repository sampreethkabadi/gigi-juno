import { useCallback, useEffect, useState } from 'react';
import {
  ConfirmMode,
  GestureDefs,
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
  mic: { mode: string; detail: string; level: number | null; last: string; missing: string[] } | null;
  childName: string;
  volume: number;
  home: boolean;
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
  const [mic, setMic] = useState<{ mode: string; detail: string; level: number | null; last: string; missing: string[] } | null>(null);
  const [childName, setChildName] = useState('');
  const [volume, setVolume] = useState(200);
  const [home, setHome] = useState(false);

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
        if (typeof msg.volume === 'number') setVolume(msg.volume);
        if (typeof msg.home === 'boolean') setHome(msg.home);
        break;
      default:
        break;
    }
  }, []);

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
    childName,
    volume,
    home,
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
