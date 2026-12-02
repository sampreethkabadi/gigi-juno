import React, { useState } from 'react';
import { ScrollView, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { ConnectionStatus } from '../../types';
import { JUNO_GESTURES, JUNO_LINES, JunoFace, STATE_LABELS } from './junoProtocol';
import { JunoStore } from './useJunoStore';
import { C, js } from './junoStyles';

interface Props {
  juno: JunoStore;
  connectionStatus: ConnectionStatus;
  isRobotCalibrated: boolean | null;
  sendJsonCommand: (obj: any) => Promise<void> | void;
  onGoToConnect: () => void;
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
}) => {
  const connected = connectionStatus === 'connected';
  const [customLine, setCustomLine] = useState('');
  const [dose, setDose] = useState<'morning' | 'bedtime'>('morning');

  const send = (obj: any) => {
    if (connected) void sendJsonCommand(obj);
  };
  const junoCmd = (action: string, extra: Record<string, any> = {}) =>
    send({ command: 'juno', action, ...extra });

  const playGesture = (name: string) => {
    // During the routine, Juno plays it so it doesn't fight its own motion.
    // Otherwise use the daemon's built-in test-gesture command.
    if (juno.running) junoCmd('gesture', { name });
    else send({ command: 'calib_test_gesture', gesture: name });
  };

  // The robot answers with 'starting' (or an error if the Juno activity isn't
  // installed yet); the store switches state only on that answer.
  const startJuno = () => send({ command: 'run', name: 'juno' });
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
        <View style={js.row}>
          <Btn label="Start Juno" kind="primary" onPress={startJuno} disabled={!connected || juno.running} />
          <Btn label="Morning" onPress={() => setDose('morning')} selected={dose === 'morning'} />
          <Btn label="Bedtime" onPress={() => setDose('bedtime')} selected={dose === 'bedtime'} />
          <Btn
            label="Start dose now"
            onPress={() => junoCmd('start_dose', { dose })}
            disabled={!connected || !juno.running}
          />
          <Btn label="Stop" kind="danger" onPress={stopJuno} disabled={!connected} />
        </View>
      </View>

      {/* Child input backup */}
      <View style={js.section}>
        <Text style={js.h2}>Child said…</Text>
        <Text style={[js.note, { marginBottom: 10 }]}>
          Use if Juno doesn't hear the word. It is logged as operator-confirmed.
        </Text>
        <View style={js.row}>
          {['done', 'now', 'later', 'yes', 'no'].map((w) => (
            <Btn key={w} label={`"${w}"`} onPress={() => junoCmd('input', { word: w })} disabled={!connected || !juno.running} />
          ))}
          <Btn label="Send caregiver alert" kind="danger" onPress={() => junoCmd('alert')} disabled={!connected || !juno.running} />
        </View>
      </View>

      {/* Gestures */}
      <View style={js.section}>
        <Text style={js.h2}>Gestures</Text>
        <Text style={[js.note, { marginBottom: 10 }]}>
          Works even when Juno isn't running (uses the calibration test command). The robot needs the juno_* gestures installed.
        </Text>
        <View style={js.row}>
          {JUNO_GESTURES.map((g) => (
            <Btn key={g.name} label={g.label} onPress={() => playGesture(g.name)} disabled={!connected} />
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
              disabled={!connected || !juno.running}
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
            disabled={!connected || !juno.running || !customLine.trim()}
          />
        </View>
      </View>

      {/* Settings */}
      <View style={js.sectionLast}>
        <Text style={js.h2}>Settings</Text>
        <Text style={[js.note, { marginBottom: 8 }]}>Face</Text>
        <View style={[js.row, { marginBottom: 14 }]}>
          {(['pebble', 'pup', 'cat', 'bear'] as JunoFace[]).map((f) => (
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
      </View>
    </ScrollView>
  );
};

export default JunoOperatorView;
