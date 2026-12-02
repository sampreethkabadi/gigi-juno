import React from 'react';
import { Image, ScrollView, Text, TouchableOpacity, View } from 'react-native';
import { ConnectionStatus } from '../../types';
import { ConfirmMode, JunoLogEntry } from './junoProtocol';
import { JunoStore } from './useJunoStore';
import { C, js } from './junoStyles';

interface Props {
  juno: JunoStore;
  connectionStatus: ConnectionStatus;
  sendJsonCommand: (obj: any) => Promise<void> | void;
}

const fmtTime = (iso: string) => {
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' });
};

const isToday = (iso: string) => {
  const d = new Date(iso);
  const n = new Date();
  return d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
};

const MODES: { key: ConfirmMode | 'clip'; label: string; detail: string; available: boolean }[] = [
  { key: 'voice', label: 'Say "done"', detail: 'Camera stays off. Most private.', available: true },
  { key: 'photo', label: 'One photo', detail: 'One picture from the dose window only.', available: true },
  { key: 'clip', label: 'Short clip', detail: 'Not in this prototype.', available: false },
];

export const JunoParentView: React.FC<Props> = ({ juno, connectionStatus, sendJsonCommand }) => {
  const connected = connectionStatus === 'connected';
  const today = juno.log.filter((e) => isToday(e.time));
  const latest: JunoLogEntry | undefined = juno.log[0];

  const setMode = (m: ConfirmMode) => {
    juno.setMode(m);
    if (connected) void sendJsonCommand({ command: 'juno', action: 'set', mode: m });
  };

  return (
    <ScrollView style={js.page} contentContainerStyle={js.content}>
      <Text style={js.h1}>Parent View</Text>
      <Text style={js.note}>
        What every caregiver in the home sees: one shared log, private alerts, and the confirmation setting.
      </Text>

      {juno.alert && (
        <View style={[js.banner, { backgroundColor: C.badSoft, borderColor: C.bad, marginTop: 16 }]}>
          <Text style={[js.body, { fontWeight: '700', color: C.bad }]}>Private alert · {fmtTime(juno.alert.time)}</Text>
          <Text style={[js.body, { marginTop: 4 }]}>{juno.alert.message}</Text>
          <View style={[js.row, { marginTop: 10 }]}>
            <TouchableOpacity style={js.btn} onPress={juno.dismissAlert} accessibilityRole="button">
              <Text style={js.btnText}>I'll check in</Text>
            </TouchableOpacity>
          </View>
        </View>
      )}

      {/* Today + streak */}
      <View style={[js.section, js.row, { gap: 40, alignItems: 'flex-start' }]}>
        <View>
          <Text style={js.note}>Today</Text>
          {today.length === 0 ? (
            <Text style={[js.body, { marginTop: 6 }]}>No doses logged yet</Text>
          ) : (
            today.map((e) => (
              <Text key={e.id} style={[js.body, { marginTop: 6 }]}>
                {e.dose[0].toUpperCase() + e.dose.slice(1)}:{' '}
                <Text style={{ color: e.result === 'confirmed' ? C.good : C.bad, fontWeight: '700' }}>
                  {e.result === 'confirmed' ? 'confirmed' : 'not confirmed'}
                </Text>
              </Text>
            ))
          )}
        </View>
        <View>
          <Text style={js.note}>Streak</Text>
          <Text style={js.bigNumber}>{juno.streak}</Text>
          <Text style={js.note}>{juno.streak === 1 ? 'day' : 'days'} in a row</Text>
        </View>
        {juno.photoB64 && juno.mode === 'photo' && (
          <View>
            <Text style={js.note}>Latest photo</Text>
            <Image
              source={{ uri: `data:image/jpeg;base64,${juno.photoB64}` }}
              style={{ width: 180, height: 135, borderRadius: 10, marginTop: 6, backgroundColor: C.soft }}
              accessibilityLabel="Photo from the latest dose window"
            />
          </View>
        )}
      </View>

      {/* Confirmation setting */}
      <View style={js.section}>
        <Text style={js.h2}>How Juno confirms a dose</Text>
        <View style={js.row}>
          {MODES.map((m) => {
            const selected = m.available && juno.mode === m.key;
            return (
              <TouchableOpacity
                key={m.key}
                onPress={m.available ? () => setMode(m.key as ConfirmMode) : undefined}
                accessibilityRole="radio"
                accessibilityState={{ selected, disabled: !m.available }}
                style={[js.btn, { width: 220 }, selected && js.btnSelected, !m.available && js.btnDisabled]}
              >
                <Text style={js.btnText}>{m.label}</Text>
                <Text style={[js.note, { marginTop: 2 }]}>{m.detail}</Text>
              </TouchableOpacity>
            );
          })}
        </View>
      </View>

      {/* Log */}
      <View style={js.sectionLast}>
        <View style={[js.row, { justifyContent: 'space-between', marginBottom: 10 }]}>
          <Text style={[js.h2, { marginBottom: 0 }]}>Dose log</Text>
          <View style={js.row}>
            <TouchableOpacity style={js.btn} onPress={juno.loadSampleData} accessibilityRole="button">
              <Text style={js.btnText}>Load sample data</Text>
            </TouchableOpacity>
            <TouchableOpacity style={js.btn} onPress={juno.clearLog} accessibilityRole="button">
              <Text style={js.btnText}>Clear</Text>
            </TouchableOpacity>
          </View>
        </View>
        {juno.log.length === 0 ? (
          <Text style={js.note}>Nothing logged yet. Doses appear here as Juno runs.</Text>
        ) : (
          <View>
            <View style={js.tableHeader}>
              <Text style={[js.th, { flex: 2 }]}>When</Text>
              <Text style={[js.th, { flex: 1.2 }]}>Dose</Text>
              <Text style={[js.th, { flex: 1.6 }]}>Result</Text>
              <Text style={[js.th, { flex: 1.2 }]}>How</Text>
              <Text style={[js.th, { flex: 1 }]}>Prompts</Text>
            </View>
            {juno.log.map((e) => (
              <View key={e.id} style={js.tableRow}>
                <Text style={[js.td, { flex: 2 }]}>{fmtTime(e.time)}</Text>
                <Text style={[js.td, { flex: 1.2 }]}>{e.dose}</Text>
                <Text style={[js.td, { flex: 1.6, color: e.result === 'confirmed' ? C.good : C.bad, fontWeight: '600' }]}>
                  {e.result === 'confirmed' ? 'Confirmed' : 'Not confirmed'}
                </Text>
                <Text style={[js.td, { flex: 1.2 }]}>{e.mode}</Text>
                <Text style={[js.td, { flex: 1 }]}>{e.prompts}</Text>
              </View>
            ))}
          </View>
        )}
        {latest && (
          <Text style={[js.note, { marginTop: 12 }]}>
            "Confirmed" means the routine was completed, not that the medicine was swallowed.
          </Text>
        )}
      </View>
    </ScrollView>
  );
};

export default JunoParentView;
