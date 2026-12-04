import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ScrollView, Text, TouchableOpacity, View } from 'react-native';
import { ConnectionStatus } from '../../types';
import { HearEntry, junoWord } from './junoProtocol';
import { JunoStore } from './useJunoStore';
import { C, js } from './junoStyles';

/**
 * Live Mic: see exactly what Juno's microphone hears, tune it, and optionally
 * use the laptop's mic (or AirPods connected to the laptop) as a second ear.
 *
 * Robot mic events only flow while this tab is open (it sends a keepalive),
 * so the Bluetooth link stays quiet during a normal demo.
 */

interface Props {
  juno: JunoStore;
  connectionStatus: ConnectionStatus;
  sendJsonCommand: (obj: any) => Promise<void> | void;
  laptop: LaptopMic;
}

const GAINS = [1, 2, 4, 8, 12, 16, 24];
const CONFS: { v: number; label: string }[] = [
  { v: 0.5, label: '0.5 lenient' },
  { v: 0.6, label: '0.6' },
  { v: 0.7, label: '0.7 default' },
  { v: 0.8, label: '0.8 strict' },
];
const HW_LEVELS = [50, 75, 90, 100];
const KEEPALIVE_MS = 20000;

const fmtClock = (ms: number) => {
  const d = new Date(ms);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
};

const SRC_LABEL: Record<string, string> = {
  robot: 'Robot mic',
  juno: 'Juno',
  laptop: 'Laptop mic',
  airpods: 'AirPods',
};

const Btn: React.FC<{
  label: string;
  onPress: () => void;
  kind?: 'primary' | 'danger' | 'plain';
  disabled?: boolean;
  selected?: boolean;
}> = ({ label, onPress, kind = 'plain', disabled, selected }) => (
  <TouchableOpacity
    onPress={disabled ? undefined : onPress}
    activeOpacity={0.8}
    accessibilityRole="button"
    accessibilityLabel={label}
    accessibilityState={{ disabled: !!disabled, selected: !!selected }}
    style={[
      js.btn,
      { paddingVertical: 7, paddingHorizontal: 12 },
      kind === 'primary' && js.btnPrimary,
      kind === 'danger' && js.btnDanger,
      selected && js.btnSelected,
      disabled && js.btnDisabled,
    ]}
  >
    <Text style={[js.btnText, kind === 'primary' && js.btnPrimaryText, kind === 'danger' && js.btnDangerText]}>
      {label}
    </Text>
  </TouchableOpacity>
);

const Meter: React.FC<{ level: number; color: string; label: string }> = ({ level, color, label }) => (
  <View
    accessibilityLabel={`${label} ${Math.round(level * 100)} percent`}
    style={{ width: 220, height: 12, borderRadius: 6, backgroundColor: C.soft, overflow: 'hidden' }}
  >
    {/* square root so normal speech (peaks around 0.1-0.5) fills a readable part of the bar */}
    <View style={{ width: `${Math.min(100, Math.round(Math.sqrt(level) * 100))}%`, height: 12, backgroundColor: color }} />
  </View>
);

// ---------------------------------------------------------------------------
// Laptop / AirPods mic (Chrome or Edge speech recognition)
// ---------------------------------------------------------------------------

type LaptopStatus = 'off' | 'starting' | 'listening' | 'error';

// Browser APIs (this app's TypeScript setup targets React Native, so no DOM types).
const G: any = globalThis as any;

function getSpeechRecognition(): any {
  return G.SpeechRecognition || G.webkitSpeechRecognition;
}

export interface LaptopMic {
  supported: boolean;
  status: LaptopStatus;
  error: string | null;
  interim: string;
  device: string;
  level: number;
  start: () => Promise<void>;
  stop: () => void;
}

function useLaptopMic(onFinal: (text: string, source: string) => void): LaptopMic {
  const [status, setStatus] = useState<LaptopStatus>('off');
  const [error, setError] = useState<string | null>(null);
  const [interim, setInterim] = useState('');
  const [device, setDevice] = useState('');
  const [level, setLevel] = useState(0);
  const enabled = useRef(false);
  const rec = useRef<any>(null);
  const stream = useRef<any>(null);
  const ctx = useRef<any>(null);
  const raf = useRef<number | null>(null);
  const deviceRef = useRef('');
  const onFinalRef = useRef(onFinal);
  onFinalRef.current = onFinal;
  const supported = !!getSpeechRecognition();

  const source = () => (/airpods/i.test(deviceRef.current) ? 'airpods' : 'laptop');

  const stopMeter = () => {
    if (raf.current !== null) cancelAnimationFrame(raf.current);
    raf.current = null;
    stream.current?.getTracks().forEach((t: any) => t.stop());
    stream.current = null;
    void ctx.current?.close().catch(() => undefined);
    ctx.current = null;
    setLevel(0);
  };

  // Meter + device name. It opens Chrome's default mic: the same one speech recognition uses.
  const startMeter = async () => {
    stopMeter();
    try {
      const s = await G.navigator.mediaDevices.getUserMedia({ audio: true });
      stream.current = s;
      const label = s.getAudioTracks()[0]?.label || 'Default microphone';
      deviceRef.current = label;
      setDevice(label);
      const AC = G.AudioContext || G.webkitAudioContext;
      const ac = new AC();
      ctx.current = ac;
      const an = ac.createAnalyser();
      an.fftSize = 2048;
      ac.createMediaStreamSource(s).connect(an);
      const buf = new Float32Array(an.fftSize);
      let last = 0;
      let held = 0;
      const tick = (t: number) => {
        an.getFloatTimeDomainData(buf);
        let peak = 0;
        for (let i = 0; i < buf.length; i++) peak = Math.max(peak, Math.abs(buf[i]));
        held = Math.max(peak, held * 0.9);
        if (t - last > 100) {
          last = t;
          setLevel(held);
        }
        raf.current = requestAnimationFrame(tick);
      };
      raf.current = requestAnimationFrame(tick);
    } catch (e: any) {
      setError(
        e?.name === 'NotAllowedError'
          ? 'Microphone permission was blocked. Click the icon at the left of the address bar, allow the microphone, then try again.'
          : `Could not open the laptop microphone: ${e?.message || e}`,
      );
    }
  };

  const startRecognition = () => {
    const SR = getSpeechRecognition();
    if (!SR) return;
    const r = new SR();
    r.lang = 'en-US';
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 1;
    r.onstart = () => setStatus('listening');
    r.onresult = (ev: any) => {
      let live = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const res = ev.results[i];
        const text = String(res[0]?.transcript || '').trim();
        if (!text) continue;
        if (res.isFinal) onFinalRef.current(text, source());
        else live += `${text} `;
      }
      setInterim(live.trim());
    };
    r.onerror = (ev: any) => {
      const code = String(ev?.error || '');
      if (code === 'no-speech' || code === 'aborted') return; // normal: silence, or we restarted it
      if (code === 'not-allowed' || code === 'service-not-allowed') {
        enabled.current = false;
        setError('Microphone permission was blocked for this site. Allow it from the address bar, then turn the laptop mic on again.');
      } else if (code === 'network') {
        setError('Speech recognition needs an internet connection (Chrome sends the audio to Google to turn it into text). Connect the laptop to Wi-Fi.');
      } else if (code === 'audio-capture') {
        setError('No microphone found. Check that the AirPods or laptop mic is connected and selected.');
      } else {
        setError(`Speech recognition error: ${code}`);
      }
      setStatus('error');
    };
    r.onend = () => {
      setInterim('');
      // Chrome ends recognition after a pause or about a minute; keep it going.
      if (enabled.current) {
        setTimeout(() => {
          if (!enabled.current) return;
          try {
            r.start();
          } catch {
            // already started
          }
        }, 300);
      } else {
        setStatus('off');
      }
    };
    rec.current = r;
    try {
      r.start();
    } catch (e: any) {
      setError(`Could not start speech recognition: ${e?.message || e}`);
      setStatus('error');
    }
  };

  const start = async () => {
    if (!supported) return;
    enabled.current = true;
    setError(null);
    setStatus('starting');
    await startMeter();
    if (enabled.current) startRecognition();
  };

  const stop = useCallback(() => {
    enabled.current = false;
    try {
      rec.current?.stop();
    } catch {
      // not running
    }
    rec.current = null;
    stopMeter();
    setStatus('off');
    setInterim('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // New AirPods connected / mic switched in the OS: follow it.
  useEffect(() => {
    const md = G.navigator?.mediaDevices;
    if (!md || !md.addEventListener) return undefined;
    const onChange = () => {
      if (!enabled.current) return;
      void startMeter();
      try {
        rec.current?.stop(); // onend restarts it on the new default mic
      } catch {
        // ignore
      }
    };
    md.addEventListener('devicechange', onChange);
    return () => md.removeEventListener('devicechange', onChange);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => stop, [stop]);

  return { supported, status, error, interim, device, level, start, stop };
}

// ---------------------------------------------------------------------------
// One transcript row
// ---------------------------------------------------------------------------

const Row: React.FC<{ e: HearEntry }> = ({ e }) => {
  let color = C.ink;
  let text = e.text;
  let italic = false;
  let note = '';
  switch (e.kind) {
    case 'final':
    case 'instant':
      color = C.good;
      text = `✓ "${e.text}"`;
      note = e.kind === 'instant' ? 'Juno word (fast)' : 'Juno word';
      break;
    case 'rejected':
      color = C.warn;
      text = `? "${e.text}"`;
      note = `too unsure to act on (needs ${(e.minConf ?? 0.7).toFixed(2)})`;
      break;
    case 'unk':
      color = C.quiet;
      text = '· speech, but none of Juno\'s words';
      break;
    case 'open':
      color = C.quiet;
      italic = true;
      text = `"${e.text}"`;
      note = 'all words (rough)';
      break;
    case 'said':
      color = C.accent;
      text = `Juno: ${e.text}`;
      note = 'robot mic paused';
      break;
    case 'ignored':
      color = C.warn;
      text = `"${e.text}"`;
      note = 'arrived while Juno was talking (its own voice), ignored';
      break;
    case 'laptop':
      color = e.sent ? C.good : C.ink;
      text = `${e.sent ? '✓ ' : ''}"${e.text}"`;
      note = e.sent ? 'sent to Juno' : 'Juno word, not sent (Juno not running)';
      break;
    case 'laptop_skip':
      color = C.quiet;
      italic = true;
      text = `"${e.text}"`;
      note = 'not a Juno word, not sent';
      break;
    default:
      break;
  }
  const confs = e.words?.filter((w) => w.w && w.w !== '[unk]' && w.c !== null);
  return (
    <View style={[js.tableRow, { alignItems: 'flex-start', gap: 10 }]}>
      <Text style={[js.note, { width: 64 }]}>{fmtClock(e.at)}</Text>
      <Text style={[js.note, { width: 80, fontWeight: '700' }]}>{SRC_LABEL[e.src] || e.src}</Text>
      <View style={{ flex: 1 }}>
        <Text style={[js.body, { color, fontStyle: italic ? 'italic' : 'normal' }]}>{text}</Text>
        {(note || (confs && confs.length > 0)) && (
          <Text style={js.note}>
            {note}
            {confs && confs.length > 0 ? `${note ? '  ·  ' : ''}sure: ${confs.map((w) => `${w.w} ${w.c}`).join(', ')}` : ''}
          </Text>
        )}
      </View>
    </View>
  );
};

// ---------------------------------------------------------------------------
// The tab
// ---------------------------------------------------------------------------

/**
 * The laptop / AirPods mic lives at the app level (App.tsx), so it keeps
 * listening while the operator switches to the Juno Operator tab.
 */
export function useJunoLaptopMic(
  juno: JunoStore,
  connectionStatus: ConnectionStatus,
  sendJsonCommand: (obj: any) => Promise<void> | void,
): LaptopMic {
  const latest = useRef({ juno, connected: connectionStatus === 'connected', send: sendJsonCommand });
  latest.current = { juno, connected: connectionStatus === 'connected', send: sendJsonCommand };
  const onWords = useCallback((text: string, source: string) => {
    const { juno: j, connected, send } = latest.current;
    const word = junoWord(text);
    const canSend = connected && j.running;
    if (word && canSend) {
      void send({ command: 'juno', action: 'heard_remote', text, source });
    }
    j.addHear({ src: source, kind: word ? 'laptop' : 'laptop_skip', text, sent: !!word && canSend });
  }, []);
  return useLaptopMic(onWords);
}

export const LiveMicView: React.FC<Props> = ({ juno, connectionStatus, sendJsonCommand, laptop }) => {
  const connected = connectionStatus === 'connected';
  const send = useRef(sendJsonCommand);
  send.current = sendJsonCommand;
  const junoCmd = (action: string, extra: Record<string, any> = {}) => {
    if (connected) void send.current({ command: 'juno', action, ...extra });
  };
  const [showAll, setShowAll] = useState(true);
  // "All words" runs a second recognizer on the robot (more CPU), so it starts off.
  const [allWords, setAllWords] = useState(false);
  const allWordsRef = useRef(allWords);
  allWordsRef.current = allWords;
  const robotTurnedOff = !!juno.mic?.notice && juno.mic?.allWords === false;
  useEffect(() => {
    if (robotTurnedOff) setAllWords(false); // the robot switched it off to protect the mic
  }, [robotTurnedOff]);
  const [now, setNow] = useState(Date.now());

  // Ask the robot for live mic events while this tab is open.
  useEffect(() => {
    if (!connected || !juno.running) return undefined;
    const on = () => void send.current({ command: 'juno', action: 'transcript', on: true, all_words: allWordsRef.current });
    on();
    const t = setInterval(on, KEEPALIVE_MS);
    return () => {
      clearInterval(t);
      void send.current({ command: 'juno', action: 'transcript', on: false });
    };
  }, [connected, juno.running]);

  // Re-render once a second so "no data for N s" stays honest.
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);

  // Loudest robot level over the last ~10 s, to spot a dead or very quiet mic.
  const recent = useRef<{ at: number; level: number }[]>([]);
  useEffect(() => {
    if (!juno.micLevel) return;
    recent.current = [...recent.current, { at: juno.micLevel.at, level: juno.micLevel.level }].filter(
      (x) => juno.micLevel!.at - x.at < 10000,
    );
  }, [juno.micLevel]);
  const recentMax = recent.current.reduce((m, x) => Math.max(m, x.level), 0);


  const lv = juno.micLevel;
  const stale = !lv || now - lv.at > 3000;
  const mic = juno.mic;
  const gain = mic?.gain ?? lv?.gain ?? 1;
  const minConf = mic?.minConf ?? 0.7;
  const highpass = mic?.highpass ?? true;
  const keywordsOk = mic?.mode === 'keywords';
  const recentRejected = juno.transcript.filter((e) => e.kind === 'rejected' && now - e.at < 60000).length;

  const tips = useMemo(() => {
    const out: { text: string; level: 'bad' | 'warn' | 'good' }[] = [];
    if (!connected) out.push({ text: 'Connect to the robot first (Connect & Console tab).', level: 'bad' });
    else if (!juno.running) out.push({ text: 'Start Juno on the Juno Operator tab. The robot mic only listens while Juno is running.', level: 'bad' });
    else {
      if (mic && !keywordsOk) {
        out.push({
          text: `The always-on listener is not running (${mic.error || mic.detail}). Juno is using Gigi's normal listening, which restarts the mic every few seconds and misses words. Stop and start Juno; if it keeps happening, another program may be holding the mic.`,
          level: 'bad',
        });
      }
      if (stale) {
        out.push({
          text: 'No live mic data from the robot for a few seconds. Either the Bluetooth link is busy (the updates catch up on their own), the mic listener stopped (Juno restarts it within 20 s), or the robot has an older Juno without Live Mic.',
          level: 'warn',
        });
      } else if (lv && lv.clip) {
        out.push({ text: 'The sound is clipping (too loud, distorted). Lower the gain.', level: 'warn' });
      } else if (!lv?.muted && recentMax < 0.03 && recent.current.length > 20) {
        out.push({
          text: 'Almost no sound in the last 10 seconds. Talk near Juno and watch the bar. If it stays flat: raise the gain, raise the hardware volume, or check the USB mic is plugged in.',
          level: 'warn',
        });
      }
      if (lv && lv.overflows > 0) {
        out.push({
          text: `The robot dropped audio ${lv.overflows} time(s) since Juno started (words spoken then are lost). If this number keeps climbing, turn "All words" off.`,
          level: 'warn',
        });
      }
      if (recentRejected >= 2) {
        out.push({
          text: 'Juno heard its words but was not sure enough. Speak closer, raise the gain a step, or lower "How sure" to 0.6.',
          level: 'warn',
        });
      }
      if (out.length === 0) out.push({ text: 'Mic looks healthy. Say "now", "later" or "done" and watch for a green ✓.', level: 'good' });
    }
    if (mic?.notice) out.push({ text: mic.notice, level: 'warn' });
    return out;
  }, [connected, juno.running, mic, keywordsOk, stale, lv, recentMax, recentRejected]);

  const rows = useMemo(
    () => [...juno.transcript].reverse().filter((e) => showAll || (e.kind !== 'open' && e.kind !== 'unk' && e.kind !== 'laptop_skip')),
    [juno.transcript, showAll],
  );

  const playClip = () => {
    if (!juno.clipUrl || !G.Audio) return;
    void new G.Audio(juno.clipUrl).play().catch(() => undefined);
  };

  const live = connected && juno.running;
  const tipColor = { bad: C.bad, warn: C.warn, good: C.good };
  const tipBg = { bad: C.badSoft, warn: C.warnSoft, good: C.goodSoft };

  return (
    <ScrollView style={js.page} contentContainerStyle={js.content}>
      <Text style={js.h1}>Live Mic</Text>
      <Text style={js.note}>
        Everything Juno's microphone hears, live. Green ✓ lines are words Juno acts on. Grey lines are everything else it
        picked up.
      </Text>

      {tips.map((t, i) => (
        <View key={i} style={[js.banner, { backgroundColor: tipBg[t.level], borderColor: tipColor[t.level], marginTop: i === 0 ? 14 : 0 }]}>
          <Text style={js.body}>{t.text}</Text>
        </View>
      ))}

      {/* Robot mic */}
      <View style={js.section}>
        <Text style={js.h2}>Robot mic</Text>
        <View style={[js.row, { marginBottom: 8 }]}>
          <Meter level={stale ? 0 : lv?.level || 0} color={lv?.clip ? C.bad : lv?.muted ? C.accent : C.good} label="Robot microphone level" />
          <Text style={js.note}>
            {stale ? 'no data' : lv?.muted ? 'paused while Juno talks' : `level ${Math.round((lv?.level || 0) * 100)}%`}
            {!stale && lv && gain !== 1 ? `  ·  before gain ${Math.round(lv.raw * 100)}%` : ''}
          </Text>
        </View>
        {mic && (
          <Text style={[js.note, { marginBottom: 8 }]}>
            {mic.device ? `Device: ${mic.device}` : 'Device: unknown'}
            {mic.rate ? `  ·  ${mic.rate / 1000} kHz` : ''}
            {`  ·  ${keywordsOk ? 'always-on keyword listening' : 'fallback listening'}`}
          </Text>
        )}
        <View style={[js.row, { marginTop: 6 }]}>
          <Text style={[js.body, { width: 130, fontWeight: '600' }]}>Gain</Text>
          {GAINS.map((g) => (
            <Btn key={g} label={`${g}×`} selected={Math.abs(gain - g) < 0.01} disabled={!live} onPress={() => junoCmd('mic_set', { gain: g })} />
          ))}
        </View>
        <Text style={[js.note, { marginLeft: 140, marginTop: 4 }]}>
          Makes a quiet mic louder before recognition. Aim for 30-60% when someone talks at a normal voice 1 m away, never red.
        </Text>
        <View style={[js.row, { marginTop: 10 }]}>
          <Text style={[js.body, { width: 130, fontWeight: '600' }]}>How sure</Text>
          {CONFS.map((c) => (
            <Btn key={c.v} label={c.label} selected={Math.abs(minConf - c.v) < 0.01} disabled={!live} onPress={() => junoCmd('mic_set', { min_conf: c.v })} />
          ))}
        </View>
        <Text style={[js.note, { marginLeft: 140, marginTop: 4 }]}>
          How certain Juno must be before acting on a word. Lower accepts more real answers but risks a false "done".
        </Text>
        <View style={[js.row, { marginTop: 10 }]}>
          <Text style={[js.body, { width: 130, fontWeight: '600' }]}>Hum filter</Text>
          <Btn label="On" selected={highpass} disabled={!live} onPress={() => junoCmd('mic_set', { highpass: true })} />
          <Btn label="Off" selected={!highpass} disabled={!live} onPress={() => junoCmd('mic_set', { highpass: false })} />
          <Text style={js.note}>Removes motor and fan rumble below speech.</Text>
        </View>
        <View style={[js.row, { marginTop: 10 }]}>
          <Text style={[js.body, { width: 130, fontWeight: '600' }]}>Hardware volume</Text>
          <Btn label="Check" disabled={!live} onPress={() => junoCmd('mic_hw')} />
          {HW_LEVELS.map((p) => (
            <Btn key={p} label={`${p}%`} disabled={!live} onPress={() => junoCmd('mic_hw', { percent: p })} />
          ))}
        </View>
        {juno.micHw && (
          <Text style={[js.note, { marginLeft: 140, marginTop: 4, color: juno.micHw.ok ? C.quiet : C.warn }]}>
            {juno.micHw.ok
              ? `Card ${juno.micHw.card ?? '?'}: ${(juno.micHw.controls || []).map((c) => `${c.name} ${c.percent ?? '?'}%`).join(', ')}`
              : juno.micHw.message}
          </Text>
        )}
        <Text style={[js.note, { marginLeft: 140, marginTop: 4 }]}>
          The USB mic's own volume. Raising it is cleaner than software gain. Try 90% first.
        </Text>
        <View style={[js.row, { marginTop: 10 }]}>
          <Text style={[js.body, { width: 130, fontWeight: '600' }]}>Listen back</Text>
          <Btn label="● Record 3 s" disabled={!live || juno.clipProgress !== null} onPress={() => junoCmd('mic_record', { seconds: 3 })} />
          <Btn label="▶ Play" disabled={!juno.clipUrl} onPress={playClip} />
          {juno.clipProgress !== null && <Text style={js.note}>receiving… {Math.round(juno.clipProgress * 100)}%</Text>}
        </View>
        <Text style={[js.note, { marginLeft: 140, marginTop: 4 }]}>
          Records what the recognizer gets (after gain and the hum filter) so you can hear if it's muffled, noisy or too quiet. Takes about 3 s to arrive.
        </Text>
      </View>

      {/* Laptop / AirPods mic */}
      <View style={js.section}>
        <Text style={js.h2}>Laptop or AirPods mic (backup ear)</Text>
        <Text style={[js.note, { marginBottom: 10 }]}>
          Uses this laptop's microphone as a second ear for Juno. Juno words it hears ("now", "later", "done", a face name) are
          sent to the robot and count exactly like the robot's own mic. To use AirPods: connect them to this laptop, then pick
          them as the input in your Sound settings (or Chrome's microphone setting). Needs Chrome or Edge and internet.
        </Text>
        {!laptop.supported ? (
          <View style={[js.banner, { backgroundColor: C.warnSoft, borderColor: C.warn }]}>
            <Text style={js.body}>This browser has no speech recognition. Open the console in Chrome or Edge.</Text>
          </View>
        ) : (
          <>
            <View style={js.row}>
              {laptop.status === 'off' || laptop.status === 'error' ? (
                <Btn label="🎙 Turn on laptop mic" kind="primary" onPress={() => void laptop.start()} />
              ) : (
                <Btn label="Turn off laptop mic" kind="danger" onPress={laptop.stop} />
              )}
              <Meter level={laptop.level} color={C.good} label="Laptop microphone level" />
              <Text style={js.note}>
                {laptop.status === 'listening'
                  ? `listening on: ${laptop.device || 'default mic'}`
                  : laptop.status === 'starting'
                    ? 'starting…'
                    : 'off'}
              </Text>
            </View>
            {laptop.error && (
              <View style={[js.banner, { backgroundColor: C.badSoft, borderColor: C.bad, marginTop: 10 }]}>
                <Text style={js.body}>{laptop.error}</Text>
              </View>
            )}
            {laptop.status === 'listening' && !juno.running && (
              <Text style={[js.note, { color: C.warn, marginTop: 8 }]}>Juno isn't running, so words are shown here but not sent.</Text>
            )}
          </>
        )}
      </View>

      {/* Transcript */}
      <View style={js.sectionLast}>
        <View style={[js.row, { justifyContent: 'space-between', marginBottom: 8 }]}>
          <Text style={[js.h2, { marginBottom: 0 }]}>Conversation</Text>
          <View style={js.row}>
            <Btn
              label={allWords ? 'All words: on' : 'All words: off'}
              selected={allWords}
              disabled={!live}
              onPress={() => {
                const next = !allWords;
                setAllWords(next);
                junoCmd('transcript', { on: true, all_words: next });
              }}
            />
            <Btn label={showAll ? 'Hide grey lines' : 'Show grey lines'} onPress={() => setShowAll((v) => !v)} />
            <Btn label="Clear" onPress={juno.clearTranscript} />
          </View>
        </View>
        <View style={[js.banner, { backgroundColor: C.soft, borderColor: C.line }]}>
          <Text style={js.note}>Hearing right now</Text>
          <Text style={js.body}>
            Robot (Juno words): {juno.partial.robot ? `"${juno.partial.robot}"` : '—'}
          </Text>
          {laptop.status === 'listening' && (
            <Text style={js.body}>Laptop: {laptop.interim ? `"${laptop.interim}"` : '—'}</Text>
          )}
        </View>
        <Text style={[js.note, { marginBottom: 8 }]}>
          "All words" also writes down everything else the robot mic hears (rough). It runs a second recognizer on the
          robot, so leave it off during the demo; it switches itself off if the robot starts dropping audio.
        </Text>
        {rows.length === 0 ? (
          <Text style={js.note}>Nothing heard yet. Newest lines appear at the top.</Text>
        ) : (
          rows.map((e) => <Row key={e.id} e={e} />)
        )}
      </View>
    </ScrollView>
  );
};
