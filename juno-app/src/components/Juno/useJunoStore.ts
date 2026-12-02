import { useCallback, useEffect, useState } from 'react';
import {
  ConfirmMode,
  GestureDefs,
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

  useEffect(() => {
    savePersisted({ log, streak, mode, face, demoTiming });
  }, [log, streak, mode, face, demoTiming]);

  // Uses functional updates only, so it is safe to call from listeners that
  // captured an older render (the transport callbacks in App.tsx do this).
  const handleEvent = useCallback((msg: any) => {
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
        setLog((prev) => [
          {
            id: newId(),
            time: msg.time || new Date().toISOString(),
            dose: msg.dose || 'dose',
            result: msg.result === 'confirmed' ? 'confirmed' : 'not_confirmed',
            mode: msg.mode || 'voice',
            prompts: typeof msg.prompts === 'number' ? msg.prompts : 0,
          },
          ...prev,
        ]);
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
      { id: newId(), time: at(0, 8), dose: 'morning', result: 'confirmed', mode: 'voice', prompts: 1 },
      { id: newId(), time: at(1, 20), dose: 'bedtime', result: 'confirmed', mode: 'voice', prompts: 2 },
      { id: newId(), time: at(1, 8), dose: 'morning', result: 'not_confirmed', mode: 'voice', prompts: 2 },
      { id: newId(), time: at(2, 20), dose: 'bedtime', result: 'confirmed', mode: 'photo', prompts: 1 },
      { id: newId(), time: at(2, 8), dose: 'morning', result: 'confirmed', mode: 'voice', prompts: 1 },
    ]);
    setStreak(2);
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
    },
    loadSampleData,
  };
}
