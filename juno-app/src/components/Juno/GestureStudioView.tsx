import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ScrollView, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { ConnectionStatus } from '../../types';
import { GestureDefs, JUNO_GESTURES, Keyframe, MOTORS, MotorName } from './junoProtocol';
import { JunoStore } from './useJunoStore';
import { C, js } from './junoStyles';

interface Props {
  juno: JunoStore;
  connectionStatus: ConnectionStatus;
  sendJsonCommand: (obj: any) => Promise<void> | void;
}

const clamp = (v: number) => Math.max(-1, Math.min(1, Math.round(v * 100) / 100));
const copy = <T,>(x: T): T => JSON.parse(JSON.stringify(x));

/** The full pose the robot is in at keyframe `index` (frames only list motors that move). */
export function poseAt(frames: Keyframe[], index: number): Partial<Record<MotorName, number>> {
  const pose: Partial<Record<MotorName, number>> = {};
  for (let i = 0; i <= index && i < frames.length; i++) Object.assign(pose, frames[i].motors);
  return pose;
}

const Small: React.FC<{ label: string; onPress: () => void; disabled?: boolean; a11y?: string }> = ({ label, onPress, disabled, a11y }) => (
  <TouchableOpacity
    onPress={disabled ? undefined : onPress}
    accessibilityRole="button"
    accessibilityLabel={a11y || label}
    style={[js.btn, { paddingVertical: 6, paddingHorizontal: 10 }, disabled && js.btnDisabled]}
  >
    <Text style={js.btnText}>{label}</Text>
  </TouchableOpacity>
);

export const GestureStudioView: React.FC<Props> = ({ juno, connectionStatus, sendJsonCommand }) => {
  const connected = connectionStatus === 'connected';
  const live = connected && juno.ready;
  const [gesture, setGesture] = useState(JUNO_GESTURES[1].name); // start on "Point"
  const [drafts, setDrafts] = useState<GestureDefs>({});
  const [selected, setSelected] = useState(0);
  const [livePose, setLivePose] = useState(true);
  const poseTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const send = (action: string, extra: Record<string, any> = {}) => {
    if (live) void sendJsonCommand({ command: 'juno', action, ...extra });
  };

  // Ask the robot for its current gestures when Juno becomes ready.
  useEffect(() => {
    if (live && !juno.gestures) send('get_gestures');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live]);

  const saved = juno.gestures?.[gesture];
  const frames: Keyframe[] = drafts[gesture] || saved || [];
  const dirty = !!drafts[gesture] && JSON.stringify(drafts[gesture]) !== JSON.stringify(saved);
  const sel = Math.min(selected, Math.max(0, frames.length - 1));

  const schedulePose = (next: Keyframe[], index: number) => {
    if (!livePose || !live) return;
    if (poseTimer.current) clearTimeout(poseTimer.current);
    poseTimer.current = setTimeout(() => send('pose', { motors: poseAt(next, index) }), 220);
  };

  const update = (next: Keyframe[], index = sel) => {
    setDrafts((d) => ({ ...d, [gesture]: next }));
    schedulePose(next, index);
  };

  const setMotor = (m: MotorName, value: number | null) => {
    const next = copy(frames);
    if (value === null) delete next[sel].motors[m];
    else next[sel].motors[m] = clamp(value);
    update(next);
  };

  const setTime = (text: string) => {
    const t = parseFloat(text);
    if (isNaN(t)) return;
    const next = copy(frames);
    next[sel].time = Math.round(t * 100) / 100;
    setDrafts((d) => ({ ...d, [gesture]: next }));
  };

  const timesOk = frames.every((f, i) => f.time > 0 && f.time <= 12 && (i === 0 || f.time > frames[i - 1].time));

  const addFrame = () => {
    const next = copy(frames);
    const base = next[sel] || { time: 0, motors: {} };
    const t = Math.round((base.time + 0.6) * 100) / 100;
    next.splice(sel + 1, 0, { time: t, motors: { ...base.motors } });
    for (let i = sel + 2; i < next.length; i++) next[i].time = Math.round((next[i].time + 0.6) * 100) / 100;
    setSelected(sel + 1);
    update(next, sel + 1);
  };

  const deleteFrame = () => {
    if (frames.length <= 1) return;
    const next = copy(frames);
    next.splice(sel, 1);
    setSelected(Math.max(0, sel - 1));
    update(next, Math.max(0, sel - 1));
  };

  const meaning = JUNO_GESTURES.find((g) => g.name === gesture);
  const pose = useMemo(() => poseAt(frames, sel), [frames, sel]);

  return (
    <ScrollView style={js.page} contentContainerStyle={js.content}>
      <Text style={js.h1}>Gesture Studio</Text>
      <Text style={js.note}>
        Tune Juno's gestures on the robot. Each keyframe sets some motors (−1 to 1) at a time in seconds; motors you leave
        out keep their last value. With Live on, the robot moves to the keyframe you're editing.
      </Text>

      {!live && (
        <View style={[js.banner, { backgroundColor: C.warnSoft, borderColor: C.warn, marginTop: 14 }]}>
          <Text style={js.body}>
            {connected ? 'Start Juno on the Juno Operator tab first. The gestures live inside Juno.' : 'Connect to the robot first.'}
          </Text>
        </View>
      )}
      {juno.lastError && (
        <View style={[js.banner, { backgroundColor: C.badSoft, borderColor: C.bad, marginTop: 14 }]}>
          <Text style={js.body}>Juno: {juno.lastError}</Text>
        </View>
      )}

      <View style={js.section}>
        <View style={js.row}>
          {JUNO_GESTURES.map((g) => (
            <TouchableOpacity
              key={g.name}
              onPress={() => {
                setGesture(g.name);
                setSelected(0);
              }}
              accessibilityRole="tab"
              accessibilityState={{ selected: gesture === g.name }}
              style={[js.btn, gesture === g.name && js.btnSelected]}
            >
              <Text style={js.btnText}>
                {g.label}
                {drafts[g.name] && JSON.stringify(drafts[g.name]) !== JSON.stringify(juno.gestures?.[g.name]) ? ' •' : ''}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
        {meaning && <Text style={[js.note, { marginTop: 8 }]}>Should read as: {meaning.meaning}</Text>}
        {gesture === 'juno_point' && (
          <Text style={[js.note, { marginTop: 4 }]}>
            Tip for pointing: put the medicine where it will be in the demo, extend the shoulder and elbow toward it, then turn the
            neck (and a little torso) the same way so Juno's gaze follows its hand. Hold the pose about 1.5 s.
          </Text>
        )}
      </View>

      {frames.length === 0 ? (
        <View style={js.sectionLast}>
          <Text style={js.note}>{live ? 'Loading gestures from the robot…' : 'Gestures appear here once Juno is running.'}</Text>
          {live && <Small label="Reload from robot" onPress={() => send('get_gestures')} />}
        </View>
      ) : (
        <>
          {/* keyframe strip */}
          <View style={js.section}>
            <Text style={js.h2}>Keyframes</Text>
            <View style={js.row}>
              {frames.map((f, i) => (
                <TouchableOpacity
                  key={i}
                  onPress={() => {
                    setSelected(i);
                    schedulePose(frames, i);
                  }}
                  accessibilityRole="button"
                  accessibilityLabel={`Keyframe ${i + 1} at ${f.time} seconds`}
                  style={[js.btn, i === sel && js.btnSelected]}
                >
                  <Text style={js.btnText}>
                    {i + 1} · {f.time.toFixed(2)} s
                  </Text>
                </TouchableOpacity>
              ))}
              <Small label="+ Add after" onPress={addFrame} disabled={frames.length >= 24} />
              <Small label="Delete" onPress={deleteFrame} disabled={frames.length <= 1} />
            </View>
          </View>

          {/* motor editor for the selected keyframe */}
          <View style={js.section}>
            <View style={[js.row, { justifyContent: 'space-between', marginBottom: 10 }]}>
              <View style={js.row}>
                <Text style={[js.h2, { marginBottom: 0 }]}>Keyframe {sel + 1} at</Text>
                <TextInput
                  style={[js.input, { minWidth: 70, width: 80 }]}
                  defaultValue={String(frames[sel].time)}
                  key={`${gesture}-${sel}-${frames[sel].time}`}
                  onEndEditing={(e) => setTime(e.nativeEvent.text)}
                  onBlur={(e: any) => setTime(e?.target?.value ?? String(frames[sel].time))}
                  accessibilityLabel="Keyframe time in seconds"
                />
                <Text style={js.body}>s</Text>
              </View>
              <TouchableOpacity
                onPress={() => setLivePose((v) => !v)}
                accessibilityRole="switch"
                accessibilityState={{ checked: livePose }}
                style={[js.btn, livePose && js.btnSelected]}
              >
                <Text style={js.btnText}>Live: {livePose ? 'on' : 'off'}</Text>
              </TouchableOpacity>
            </View>
            {!timesOk && (
              <Text style={[js.note, { color: C.bad, marginBottom: 8 }]}>
                Keyframe times must go up, between 0 and 12 s.
              </Text>
            )}
            {MOTORS.map((m) => {
              const own = frames[sel].motors[m.name];
              const set = own !== undefined;
              const shown = set ? own! : pose[m.name];
              return (
                <View key={m.name} style={[js.row, { paddingVertical: 6, borderBottomWidth: 1, borderBottomColor: C.soft }]}>
                  <View style={{ width: 170 }}>
                    <Text style={[js.body, { fontWeight: '600' }]}>{m.label}</Text>
                    <Text style={[js.note, { fontSize: 11 }]}>{m.hint}</Text>
                  </View>
                  {set ? (
                    <>
                      <Small label="−0.1" a11y={`${m.label} minus 0.1`} onPress={() => setMotor(m.name, own! - 0.1)} />
                      <Small label="−" a11y={`${m.label} minus 0.02`} onPress={() => setMotor(m.name, own! - 0.02)} />
                      <View style={{ width: 160, height: 10, backgroundColor: C.soft, borderRadius: 5 }}>
                        <View style={{ position: 'absolute', left: 79, width: 2, height: 10, backgroundColor: C.line }} />
                        <View
                          style={{
                            position: 'absolute',
                            left: 80 + Math.min(0, own!) * 80,
                            width: Math.abs(own!) * 80,
                            height: 10,
                            borderRadius: 5,
                            backgroundColor: C.accent,
                          }}
                        />
                      </View>
                      <Text style={[js.body, { width: 52, textAlign: 'right', fontVariant: ['tabular-nums'] as any }]}>
                        {own!.toFixed(2)}
                      </Text>
                      <Small label="+" a11y={`${m.label} plus 0.02`} onPress={() => setMotor(m.name, own! + 0.02)} />
                      <Small label="+0.1" a11y={`${m.label} plus 0.1`} onPress={() => setMotor(m.name, own! + 0.1)} />
                      <Small label="0" a11y={`${m.label} to center`} onPress={() => setMotor(m.name, 0)} />
                      <Small label="Don't move" a11y={`${m.label} keep previous`} onPress={() => setMotor(m.name, null)} />
                    </>
                  ) : (
                    <>
                      <Text style={[js.note, { width: 260 }]}>
                        Keeps {shown === undefined ? 'its current position' : `previous value ${shown.toFixed(2)}`}
                      </Text>
                      <Small label="Move in this keyframe" a11y={`${m.label} move in this keyframe`} onPress={() => setMotor(m.name, shown ?? 0)} />
                    </>
                  )}
                </View>
              );
            })}
          </View>

          {/* actions */}
          <View style={js.sectionLast}>
            <View style={js.row}>
              <TouchableOpacity
                onPress={live && timesOk ? () => send('play_frames', { frames }) : undefined}
                accessibilityRole="button"
                style={[js.btn, js.btnPrimary, !(live && timesOk) && js.btnDisabled]}
              >
                <Text style={[js.btnText, js.btnPrimaryText]}>▶ Play whole gesture</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={live && timesOk && dirty ? () => send('save_gesture', { name: gesture, frames }) : undefined}
                accessibilityRole="button"
                style={[js.btn, !(live && timesOk && dirty) && js.btnDisabled]}
              >
                <Text style={js.btnText}>Save to robot</Text>
              </TouchableOpacity>
              <Small
                label="Undo my changes"
                disabled={!dirty}
                onPress={() =>
                  setDrafts((d) => {
                    const n = { ...d };
                    delete n[gesture];
                    return n;
                  })
                }
              />
              <Small
                label="Back to original"
                disabled={!live}
                onPress={() => {
                  send('reset_gesture', { name: gesture });
                  setDrafts((d) => {
                    const n = { ...d };
                    delete n[gesture];
                    return n;
                  });
                }}
              />
              <Small label="All motors home" disabled={!live} onPress={() => send('pose', { motors: { neck: 0, torso: 0, right_shoulder: 0, left_shoulder: 0, right_elbow: 0, left_elbow: 0 } })} />
            </View>
            <Text style={[js.note, { marginTop: 10 }]}>
              {dirty
                ? 'Unsaved changes. "Save to robot" keeps them after restarts.'
                : juno.lastSaved === gesture
                ? 'Saved on the robot.'
                : 'This is the version on the robot.'}
            </Text>
          </View>
        </>
      )}
    </ScrollView>
  );
};

export default GestureStudioView;
