import React, { useEffect, useRef, useState } from 'react';
import { Image, ScrollView, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { ConnectionStatus } from '../../types';
import { JUNO_GESTURES, JUNO_LINES, JunoFace, NEXT_STEP, STATE_LABELS } from './junoProtocol';

// Laptop local time, sent with every command: the robot's clock can be weeks off.
const localNow = () => {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
};
import { JunoStore } from './useJunoStore';
import type { LaptopMic } from './LiveMicView';
import { C, js } from './junoStyles';

interface Props {
  juno: JunoStore;
  connectionStatus: ConnectionStatus;
  isRobotCalibrated: boolean | null;
  sendJsonCommand: (obj: any) => Promise<void> | void;
  onGoToConnect: () => void;
  laptopMic?: LaptopMic;
  onGoToLiveMic?: () => void;
}

const Btn: React.FC<{
  label: string;
  onPress: () => void;
  kind?: 'primary' | 'danger' | 'plain';
  disabled?: boolean;
  selected?: boolean;
  a11y?: string;
}> = ({ label, onPress, kind = 'plain', disabled, selected, a11y }) => (
  <TouchableOpacity
    onPress={disabled ? undefined : onPress}
    activeOpacity={0.8}
    accessibilityRole="button"
    accessibilityLabel={a11y || label}
    accessibilityState={{ disabled: !!disabled, selected: !!selected }}
    style={[
      js.btn,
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

export const JunoOperatorView: React.FC<Props> = ({
  juno,
  connectionStatus,
  isRobotCalibrated,
  sendJsonCommand,
  onGoToConnect,
  laptopMic,
  onGoToLiveMic,
}) => {
  const connected = connectionStatus === 'connected';
  const [customLine, setCustomLine] = useState('');
  const [nameDraft, setNameDraft] = useState<string | null>(null);
  const [dose, setDose] = useState<'morning' | 'bedtime'>('morning');

  const send = (obj: any) => {
    if (connected) void sendJsonCommand(obj);
  };
  const junoCmd = (action: string, extra: Record<string, any> = {}) =>
    send({ command: 'juno', action, now: localNow(), ...extra });

  // Juno's gestures live inside the Juno activity (so the professor's updater
  // can't remove them), so they play through the running routine.
  const live = juno.running && juno.state !== 'loading';
  const playGesture = (name: string) => {
    if (live) junoCmd('gesture', { name });
  };

  // Juno usually starts by itself at power-on. Ask first ("hello"); only if no
  // Juno answers do we launch it, so pressing Start never restarts a running Juno.
  const latest = useRef(juno);
  latest.current = juno;
  const startTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (startTimer.current) clearTimeout(startTimer.current);
  }, []);
  const startJuno = () => {
    send({ command: 'juno', action: 'hello', now: localNow() });
    if (startTimer.current) clearTimeout(startTimer.current);
    startTimer.current = setTimeout(() => {
      if (!latest.current.running) send({ command: 'run', name: 'juno' });
    }, 1500);
  };
  const stopJuno = () => {
    send({ command: 'stop' });
    juno.setLocalState('stopped');
  };

  const stateColor =
    juno.state === 'alerted' ? C.bad : juno.state === 'celebrate' ? C.good : juno.running ? C.accent : C.quiet;

  return (
    <ScrollView style={js.page} contentContainerStyle={js.content}>
      <Text style={js.h1}>Juno Operator</Text>
      <Text style={js.note}>
        Runs the demo and is the remote backup if speech recognition misses a word.
      </Text>

      {!connected && (
        <View style={[js.banner, { backgroundColor: C.warnSoft, borderColor: C.warn, marginTop: 14 }]}>
          <Text style={js.body}>Not connected to the robot. Buttons are disabled until you connect.</Text>
          <View style={[js.row, { marginTop: 10 }]}>
            <Btn label="Go to Connect" onPress={onGoToConnect} kind="primary" />
          </View>
        </View>
      )}
      {juno.lastError && (
        <View style={[js.banner, { backgroundColor: C.badSoft, borderColor: C.bad, marginTop: 14 }]}>
          <Text style={js.body}>Juno: {juno.lastError}</Text>
        </View>
      )}
      {connected && isRobotCalibrated === false && (
        <View style={[js.banner, { backgroundColor: C.badSoft, borderColor: C.bad, marginTop: 14 }]}>
          <Text style={js.body}>Motors are uncalibrated, so the robot will refuse to move. Use the Motor Calibration tab first.</Text>
        </View>
      )}

      {/* Routine */}
      <View style={js.section}>
        <Text style={js.h2}>Routine</Text>
        <View style={[js.row, { marginBottom: 12 }]}>
          <View style={[js.pill, { backgroundColor: C.soft }]}>
            <Text style={[js.pillText, { color: stateColor }]}>{STATE_LABELS[juno.state]}</Text>
          </View>
          <Text style={js.note}>
            Prompts used: {juno.prompts} of 2{juno.lastHeard ? `  ·  Last heard: "${juno.lastHeard}"` : ''}
          </Text>
        </View>
        {juno.mic && (
          <View style={[js.row, { marginBottom: 12 }]}>
            <Text style={[js.note, { color: juno.mic.mode === 'keywords' ? C.good : C.warn, fontWeight: '600' }]}>
              Mic: {juno.mic.mode === 'keywords' ? 'always-on keyword listening' : 'fallback listening'}
            </Text>
            {juno.mic.level !== null && (
              <View
                accessibilityLabel={`Microphone level ${Math.round((juno.mic.level || 0) * 100)} percent`}
                style={{ width: 120, height: 8, borderRadius: 4, backgroundColor: C.soft, overflow: 'hidden' }}
              >
                <View
                  style={{
                    width: `${Math.min(100, Math.round(Math.sqrt(juno.mic.level || 0) * 100))}%`,
                    height: 8,
                    backgroundColor: (juno.mic.level || 0) < 0.01 ? C.bad : C.good,
                  }}
                />
              </View>
            )}
            {juno.mic.last ? <Text style={js.note}>Mic last heard: "{juno.mic.last}"</Text> : null}
            {juno.mic.mode !== 'keywords' && juno.mic.detail ? <Text style={[js.note, { color: C.warn }]}>{juno.mic.detail}</Text> : null}
            {juno.mic.missing.length > 0 && (
              <Text style={[js.note, { color: C.warn }]}>Words the model doesn't know: {juno.mic.missing.join(', ')}</Text>
            )}
          </View>
        )}
        {laptopMic && laptopMic.supported && (
          <View style={[js.row, { marginBottom: 12 }]}>
            {laptopMic.status === 'off' || laptopMic.status === 'error' ? (
              <Btn label="🎙 Use laptop mic too" onPress={() => void laptopMic.start()} a11y="Turn on the laptop or AirPods microphone" />
            ) : (
              <Btn label="Laptop mic: on (turn off)" selected onPress={laptopMic.stop} a11y="Turn off the laptop microphone" />
            )}
            <Text style={js.note}>
              {laptopMic.status === 'listening'
                ? `Listening on ${laptopMic.device || 'the default mic'}${laptopMic.interim ? `: "${laptopMic.interim}"` : ''}`
                : laptopMic.error || 'A second ear for Juno (laptop or AirPods).'}
            </Text>
            {onGoToLiveMic && <Btn label="Open Live Mic" onPress={onGoToLiveMic} />}
          </View>
        )}
        {NEXT_STEP[juno.state] && (
          <Text style={[js.body, { marginBottom: 12, fontWeight: '600' }]}>Next: {NEXT_STEP[juno.state]}</Text>
        )}
        <View style={js.row}>
          {!juno.running ? (
            <Btn label="1. Start Juno" kind="primary" onPress={startJuno} disabled={!connected} />
          ) : (
            <Btn
              label="2. ▶ Start dose now"
              kind="primary"
              onPress={() => junoCmd('start_dose', { dose })}
              disabled={!connected || !juno.ready}
              a11y="Start dose now"
            />
          )}
          <Btn label="Morning" onPress={() => setDose('morning')} selected={dose === 'morning'} />
          <Btn label="Bedtime" onPress={() => setDose('bedtime')} selected={dose === 'bedtime'} />
          <Btn label="Stop Juno" kind="danger" onPress={stopJuno} disabled={!connected || !juno.running} />
        </View>
      </View>

      {/* Child input backup */}
      <View style={js.section}>
        <Text style={js.h2}>Child said…</Text>
        <Text style={[js.note, { marginBottom: 10 }]}>
          Use if Juno doesn't hear the word. It is logged as operator-confirmed.
        </Text>
        <View style={js.row}>
          {(juno.state === 'choose_face' ? ['pup', 'cat', 'bear'] : ['done', 'yes', 'now', 'later']).map((w) => (
            <Btn key={w} label={`"${w}"`} onPress={() => junoCmd('input', { word: w })} disabled={!connected || !live} />
          ))}
          <Btn label="Send caregiver alert" kind="danger" onPress={() => junoCmd('alert')} disabled={!connected || !live} />
        </View>
      </View>

      {/* Gestures */}
      <View style={js.section}>
        <Text style={js.h2}>Gestures</Text>
        <Text style={[js.note, { marginBottom: 10 }]}>
          Start Juno first: the gestures are part of the Juno routine. Use these to test and tune each motion.
        </Text>
        <View style={js.row}>
          {JUNO_GESTURES.map((g) => (
            <Btn key={g.name} label={g.label} onPress={() => playGesture(g.name)} disabled={!connected || !live} />
          ))}
          <Btn label="Home" onPress={() => send({ command: 'calib_home' })} disabled={!connected || juno.running} />
        </View>
      </View>

      {/* Lines */}
      <View style={js.section}>
        <Text style={js.h2}>Say a line</Text>
        <Text style={[js.note, { marginBottom: 10 }]}>Only while Juno is running.</Text>
        <View style={js.row}>
          {JUNO_LINES.map((l) => (
            <Btn
              key={l.label}
              label={l.label}
              onPress={() => junoCmd('say', { text: l.text, gesture: l.gesture })}
              disabled={!connected || !live}
              a11y={`Say: ${l.text}`}
            />
          ))}
        </View>
        <View style={[js.row, { marginTop: 10 }]}>
          <TextInput
            style={[js.input, { flex: 1 }]}
            value={customLine}
            onChangeText={setCustomLine}
            placeholder="Type a short line for Juno to say"
            placeholderTextColor={C.quiet}
            accessibilityLabel="Custom line for Juno to say"
          />
          <Btn
            label="Say"
            onPress={() => {
              if (customLine.trim()) {
                junoCmd('say', { text: customLine.trim() });
                setCustomLine('');
              }
            }}
            disabled={!connected || !live || !customLine.trim()}
          />
        </View>
      </View>

      {/* Settings */}
      <View style={js.sectionLast}>
        <Text style={js.h2}>Settings</Text>
        <Text style={[js.note, { marginBottom: 8 }]}>Child's name (Juno says it in the greeting)</Text>
        <View style={[js.row, { marginBottom: 14 }]}>
          <TextInput
            style={js.input}
            value={nameDraft ?? juno.childName}
            onChangeText={setNameDraft}
            placeholder="e.g. Maya"
            placeholderTextColor={C.quiet}
            accessibilityLabel="Child's name"
          />
          <Btn
            label="Save name"
            onPress={() => {
              junoCmd('set', { child_name: (nameDraft ?? juno.childName).trim() });
              setNameDraft(null);
            }}
            disabled={!connected || !juno.ready || nameDraft === null}
          />
        </View>
        <Text style={[js.note, { marginBottom: 8 }]}>When the robot turns on</Text>
        <View style={[js.row, { marginBottom: 14 }]}>
          <Btn label="Start Juno" selected={juno.home} onPress={() => junoCmd('set', { home: true })} disabled={!connected || !live} a11y="Power on: start Juno" />
          <Btn label="Start Gigi (professor's)" selected={!juno.home} onPress={() => junoCmd('set', { home: false })} disabled={!connected || !live} a11y="Power on: start Gigi" />
        </View>
        <Text style={[js.note, { marginBottom: 8 }]}>Face</Text>
        <View style={[js.row, { marginBottom: 14 }]}>
          {(['pup', 'cat', 'bear'] as JunoFace[]).map((f) => (
            <Btn
              key={f}
              label={f[0].toUpperCase() + f.slice(1)}
              selected={juno.face === f}
              onPress={() => {
                juno.setFace(f);
                junoCmd('set', { face: f });
              }}
            />
          ))}
        </View>
        <View style={[js.row, { marginBottom: 14 }]}>
          <Btn label="Ask the child to pick a face" onPress={() => junoCmd('ask_face')} disabled={!connected || !juno.ready} />
          <Text style={js.note}>Juno asks "Pup, cat, or bear?" (Feature 4)</Text>
        </View>
        <Text style={[js.note, { marginBottom: 8 }]}>Camera (used only in photo mode)</Text>
        <View style={[js.row, { marginBottom: 14, alignItems: 'flex-start' }]}>
          <Btn label="Take a test photo" onPress={() => junoCmd('test_photo')} disabled={!connected || !juno.ready} />
          {juno.testPhotoB64 ? (
            <Image
              source={{ uri: `data:image/jpeg;base64,${juno.testPhotoB64}` }}
              style={{ width: 200, height: 150, borderRadius: 10, backgroundColor: C.soft }}
              accessibilityLabel="Test photo from Juno's camera"
            />
          ) : (
            <Text style={js.note}>Checks where the camera points. Test photos are never saved.</Text>
          )}
        </View>
        <Text style={[js.note, { marginBottom: 8 }]}>Wait times</Text>
        <View style={js.row}>
          <Btn
            label="Demo (about 20 s)"
            selected={juno.demoTiming}
            onPress={() => {
              juno.setDemoTiming(true);
              junoCmd('set', { demo_timing: true });
            }}
          />
          <Btn
            label="Real (10 min)"
            selected={!juno.demoTiming}
            onPress={() => {
              juno.setDemoTiming(false);
              junoCmd('set', { demo_timing: false });
            }}
          />
        </View>
        <Text style={[js.note, { marginTop: 14, marginBottom: 8 }]}>Voice volume</Text>
        <View style={js.row}>
          {[1, 1.5, 2, 3, 4].map((b) => (
            <Btn
              key={b}
              label={b === 1 ? 'Normal' : `${b}×`}
              selected={Math.abs(juno.voiceBoost - b) < 0.01}
              disabled={!connected || !juno.running}
              onPress={() => junoCmd('set', { voice_boost: b })}
              a11y={`Voice volume ${b === 1 ? 'normal' : `${b} times`}`}
            />
          ))}
        </View>
        <Text style={[js.note, { marginTop: 6 }]}>
          Makes Juno's voice louder before it reaches the screen's speakers. Juno says a test line after each change.
          Higher settings also squeeze the loudest parts so they don't crackle; if it sounds harsh, go one step down.
        </Text>
      </View>
    </ScrollView>
  );
};

export default JunoOperatorView;
