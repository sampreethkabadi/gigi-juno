import React, { useState } from 'react';
import { Image, ScrollView, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { ConnectionStatus } from '../../types';
import { ConfirmMode, HOW_LABELS, JunoLogEntry, Supply } from './junoProtocol';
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
  { key: 'voice', label: 'Voice only', detail: 'Child says "done". Camera stays off. Most private.', available: true },
  { key: 'photo', label: 'Camera check', detail: 'Juno watches for the sip and sends one photo.', available: true },
  { key: 'clip', label: 'Short clip', detail: 'Not in this prototype.', available: false },
];

const fmtDay = (ymd: string | null) => {
  if (!ymd) return '';
  const [y, m, d] = ymd.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
};

/** One sentence explaining a count check, or null. */
export function checkMessage(s: Supply | null): { text: string; ok: boolean } | null {
  const c = s?.last_check;
  if (!c || c.diff === null || c.expected === null) return null;
  if (c.diff === 0) return { text: `Count matches Juno's log (${c.counted} left).`, ok: true };
  const n = Math.abs(c.diff);
  const doses = n === 1 ? 'dose' : 'doses';
  return c.diff > 0
    ? { text: `${n} more ${doses} left than expected (${c.counted} counted, ${c.expected} expected). ${n === 1 ? 'A dose' : `${n} doses`} Juno logged may not have been taken.`, ok: false }
    : { text: `${n} fewer ${doses} left than expected (${c.counted} counted, ${c.expected} expected). Medicine was used without Juno logging it, or some was lost.`, ok: false };
}

export const JunoParentView: React.FC<Props> = ({ juno, connectionStatus, sendJsonCommand }) => {
  const connected = connectionStatus === 'connected';
  const [refill, setRefill] = useState('');
  const [count, setCount] = useState('');
  const today = juno.log.filter((e) => isToday(e.time));
  const sendJuno = (action: string, extra: Record<string, any>) => {
    if (connected) void sendJsonCommand({ command: 'juno', action, ...extra });
  };
  const check = checkMessage(juno.supply);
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

      {/* Medicine count */}
      <View style={js.section}>
        <Text style={js.h2}>Medicine count</Text>
        <View style={[js.row, { gap: 40, alignItems: 'flex-start', marginBottom: 12 }]}>
          <View>
            <Text style={js.note}>Doses left</Text>
            <Text style={js.bigNumber}>{juno.supply?.doses_left ?? '–'}</Text>
            {juno.supply?.runs_out && <Text style={js.note}>Runs out about {fmtDay(juno.supply.runs_out)}</Text>}
          </View>
          <View style={{ flex: 1, minWidth: 260 }}>
            {check ? (
              <View style={[js.banner, { backgroundColor: check.ok ? C.goodSoft : C.warnSoft, borderColor: check.ok ? C.good : C.warn }]}>
                <Text style={js.body}>{check.text}</Text>
              </View>
            ) : (
              <Text style={js.note}>
                Each dose Juno confirms takes one off the count. Count the medicine now and then: if the count and Juno's log
                disagree, you'll see it here.
              </Text>
            )}
          </View>
        </View>
        <View style={[js.row, { marginBottom: 8 }]}>
          <Text style={[js.body, { width: 150 }]}>New bottle</Text>
          <TextInput style={[js.input, { minWidth: 90, width: 90 }]} value={refill} onChangeText={setRefill} keyboardType="numeric" placeholder="30" placeholderTextColor={C.quiet} accessibilityLabel="Doses in the new bottle" />
          <TouchableOpacity
            style={[js.btn, (!connected || !refill) && js.btnDisabled]}
            onPress={connected && refill ? () => { sendJuno('set_supply', { doses: Number(refill) }); setRefill(''); } : undefined}
            accessibilityRole="button"
          >
            <Text style={js.btnText}>Set doses</Text>
          </TouchableOpacity>
        </View>
        <View style={js.row}>
          <Text style={[js.body, { width: 150 }]}>I counted</Text>
          <TextInput style={[js.input, { minWidth: 90, width: 90 }]} value={count} onChangeText={setCount} keyboardType="numeric" placeholder="12" placeholderTextColor={C.quiet} accessibilityLabel="Doses counted" />
          <TouchableOpacity
            style={[js.btn, (!connected || !count) && js.btnDisabled]}
            onPress={connected && count ? () => { sendJuno('count_check', { counted: Number(count) }); setCount(''); } : undefined}
            accessibilityRole="button"
          >
            <Text style={js.btnText}>Check count</Text>
          </TouchableOpacity>
        </View>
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
              <Text style={[js.th, { flex: 2.2 }]}>How</Text>
              <Text style={[js.th, { flex: 0.8 }]}>Prompts</Text>
            </View>
            {juno.log.map((e) => (
              <View key={e.id} style={js.tableRow}>
                <Text style={[js.td, { flex: 2 }]}>{fmtTime(e.time)}</Text>
                <Text style={[js.td, { flex: 1.2 }]}>{e.dose}</Text>
                <Text style={[js.td, { flex: 1.6, color: e.result === 'confirmed' ? C.good : C.bad, fontWeight: '600' }]}>
                  {e.result === 'confirmed' ? 'Confirmed' : 'Not confirmed'}
                </Text>
                <View style={{ flex: 2.2, flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
                  <Text style={js.td}>
                    {e.result === 'confirmed' ? HOW_LABELS[e.mode] || e.mode : '–'}
                    {e.photo ? ' · photo' : ''}
                  </Text>
                  {e.result === 'confirmed' && e.mode !== 'camera' && (
                    e.parent_confirmed ? (
                      <Text style={[js.td, { color: C.good, fontWeight: '600' }]}>✓ parent</Text>
                    ) : (
                      <TouchableOpacity
                        onPress={() => {
                          juno.confirmLocal(e.id);
                          sendJuno('parent_confirm', { id: e.id });
                        }}
                        accessibilityRole="button"
                        accessibilityLabel={`Confirm ${e.dose} dose`}
                        style={[js.btn, { paddingVertical: 2, paddingHorizontal: 8 }]}
                      >
                        <Text style={[js.btnText, { fontSize: 12 }]}>Confirm</Text>
                      </TouchableOpacity>
                    )
                  )}
                </View>
                <Text style={[js.td, { flex: 0.8 }]}>{e.prompts}</Text>
              </View>
            ))}
          </View>
        )}
        {latest && (
          <Text style={[js.note, { marginTop: 12 }]}>
            Juno confirms the routine happened (a sip seen, or "done" said). It can't prove the medicine was swallowed; the
            medicine count above catches doses that were logged but not taken.
          </Text>
        )}
      </View>
    </ScrollView>
  );
};

export default JunoParentView;
