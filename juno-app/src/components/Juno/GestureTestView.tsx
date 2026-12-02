import React, { useEffect, useMemo, useState } from 'react';
import { Platform, ScrollView, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { ConnectionStatus } from '../../types';
import { JUNO_GESTURES } from './junoProtocol';
import { C, js } from './junoStyles';

type Answer = 'correct' | 'incorrect' | 'uncertain';

interface Trial {
  id: string;
  time: string;
  tester: string;
  gesture: string;
  answer: Answer;
  said: string;
}

interface Props {
  connectionStatus: ConnectionStatus;
  sendJsonCommand: (obj: any) => Promise<void> | void;
  junoRunning: boolean;
}

const STORAGE_KEY = 'juno_gesture_trials_v1';
const TARGET = 0.8; // Table 5: at least 80% correct on the first try

const shuffle = <T,>(arr: T[]): T[] => {
  const a = [...arr];
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
};

const loadTrials = (): Trial[] => {
  try {
    if (typeof localStorage === 'undefined') return [];
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
  } catch {
    return [];
  }
};

const csvCell = (v: string) => `"${String(v).replace(/"/g, '""')}"`;

export const GestureTestView: React.FC<Props> = ({ connectionStatus, sendJsonCommand, junoRunning }) => {
  const connected = connectionStatus === 'connected';
  const [trials, setTrials] = useState<Trial[]>(loadTrials);
  const [tester, setTester] = useState('T01');
  const [order, setOrder] = useState(() => shuffle(JUNO_GESTURES));
  const [step, setStep] = useState(0);
  const [said, setSaid] = useState('');
  const [showMeaning, setShowMeaning] = useState(false);

  useEffect(() => {
    try {
      if (typeof localStorage !== 'undefined') localStorage.setItem(STORAGE_KEY, JSON.stringify(trials));
    } catch {}
  }, [trials]);

  const current = order[step];
  const finished = step >= order.length;

  const play = () => {
    if (!connected || !junoRunning || !current) return;
    void sendJsonCommand({ command: 'juno', action: 'gesture', name: current.name, now: new Date().toISOString().slice(0, 19) });
  };

  const record = (answer: Answer) => {
    if (!current) return;
    setTrials((prev) => [
      ...prev,
      {
        id: `${Date.now()}-${prev.length}`,
        time: new Date().toISOString(),
        tester: tester.trim() || 'unnamed',
        gesture: current.name,
        answer,
        said: said.trim(),
      },
    ]);
    setSaid('');
    setShowMeaning(false);
    setStep((s) => s + 1);
  };

  const nextTester = () => {
    const m = tester.match(/^(.*?)(\d+)$/);
    if (m) setTester(`${m[1]}${String(Number(m[2]) + 1).padStart(m[2].length, '0')}`);
    setOrder(shuffle(JUNO_GESTURES));
    setStep(0);
  };

  const summary = useMemo(
    () =>
      JUNO_GESTURES.map((g) => {
        const rows = trials.filter((t) => t.gesture === g.name);
        const correct = rows.filter((t) => t.answer === 'correct').length;
        return { g, n: rows.length, correct, rate: rows.length ? correct / rows.length : null };
      }),
    [trials]
  );

  const exportCsv = () => {
    const header = ['time', 'tester', 'gesture', 'intended_meaning', 'answer', 'tester_said'];
    const lines = trials.map((t) => {
      const meaning = JUNO_GESTURES.find((g) => g.name === t.gesture)?.meaning || '';
      return [t.time, t.tester, t.gesture, meaning, t.answer, t.said].map(csvCell).join(',');
    });
    const csv = [header.join(','), ...lines].join('\n');
    const g: any = globalThis;
    if (Platform.OS === 'web' && g.document) {
      const document = g.document;
      const blob = new Blob([csv], { type: 'text/csv' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `juno_gesture_test_${new Date().toISOString().slice(0, 10)}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    }
  };

  const clearAll = () => {
    const g: any = globalThis;
    const ok = typeof g.confirm === 'function' ? g.confirm('Delete all recorded trials?') : true;
    if (ok) {
      setTrials([]);
      setStep(0);
    }
  };

  return (
    <ScrollView style={js.page} contentContainerStyle={js.content}>
      <Text style={js.h1}>Gesture Test</Text>
      <Text style={js.note}>
        Play each gesture with no explanation and record the tester's first reading. Order is shuffled per tester.
        Target: at least 80% correct on the first try for each gesture.
      </Text>

      <View style={js.section}>
        <View style={js.row}>
          <Text style={js.body}>Tester ID</Text>
          <TextInput
            style={js.input}
            value={tester}
            onChangeText={setTester}
            accessibilityLabel="Tester ID"
          />
          <Text style={js.note}>
            {finished ? 'All 6 done' : `Gesture ${step + 1} of ${order.length}`}
          </Text>
        </View>
      </View>

      <View style={js.section}>
        {finished ? (
          <View>
            <Text style={js.body}>This tester has seen all 6 gestures.</Text>
            <View style={[js.row, { marginTop: 10 }]}>
              <TouchableOpacity style={[js.btn, js.btnPrimary]} onPress={nextTester} accessibilityRole="button">
                <Text style={[js.btnText, js.btnPrimaryText]}>Next tester</Text>
              </TouchableOpacity>
            </View>
          </View>
        ) : (
          <View>
            <View style={js.row}>
              <TouchableOpacity
                style={[js.btn, js.btnPrimary, (!connected || !junoRunning) && js.btnDisabled]}
                onPress={play}
                accessibilityRole="button"
                accessibilityLabel="Play this gesture on the robot"
              >
                <Text style={[js.btnText, js.btnPrimaryText]}>▶ Play gesture {step + 1}</Text>
              </TouchableOpacity>
              <TouchableOpacity style={js.btn} onPress={() => setShowMeaning((v) => !v)} accessibilityRole="button">
                <Text style={js.btnText}>{showMeaning ? 'Hide answer' : 'Show answer (researcher)'}</Text>
              </TouchableOpacity>
              {showMeaning && (
                <Text style={js.body}>
                  {current.label}: <Text style={{ color: C.quiet }}>{current.meaning}</Text>
                </Text>
              )}
            </View>
            {(!connected || !junoRunning) && (
              <Text style={[js.note, { marginTop: 8 }]}>
                {!connected ? 'Connect to the robot' : 'Start Juno on the Juno Operator tab'} to play gestures. You can still record answers.
              </Text>
            )}
            <TextInput
              style={[js.input, { marginTop: 12 }]}
              value={said}
              onChangeText={setSaid}
              placeholder="What the tester said it means (optional)"
              placeholderTextColor={C.quiet}
              accessibilityLabel="What the tester said"
            />
            <View style={[js.row, { marginTop: 12 }]}>
              <TouchableOpacity style={[js.btn, { borderColor: C.good, backgroundColor: C.goodSoft }]} onPress={() => record('correct')} accessibilityRole="button">
                <Text style={[js.btnText, { color: C.good }]}>Correct</Text>
              </TouchableOpacity>
              <TouchableOpacity style={[js.btn, js.btnDanger]} onPress={() => record('incorrect')} accessibilityRole="button">
                <Text style={[js.btnText, js.btnDangerText]}>Incorrect</Text>
              </TouchableOpacity>
              <TouchableOpacity style={[js.btn, { borderColor: C.warn, backgroundColor: C.warnSoft }]} onPress={() => record('uncertain')} accessibilityRole="button">
                <Text style={[js.btnText, { color: C.warn }]}>Uncertain</Text>
              </TouchableOpacity>
            </View>
          </View>
        )}
      </View>

      <View style={js.sectionLast}>
        <View style={[js.row, { justifyContent: 'space-between', marginBottom: 10 }]}>
          <Text style={[js.h2, { marginBottom: 0 }]}>Results ({trials.length} trials)</Text>
          <View style={js.row}>
            <TouchableOpacity style={[js.btn, trials.length === 0 && js.btnDisabled]} onPress={trials.length ? exportCsv : undefined} accessibilityRole="button">
              <Text style={js.btnText}>Export CSV</Text>
            </TouchableOpacity>
            <TouchableOpacity style={js.btn} onPress={clearAll} accessibilityRole="button">
              <Text style={js.btnText}>Clear all</Text>
            </TouchableOpacity>
          </View>
        </View>
        <View style={js.tableHeader}>
          <Text style={[js.th, { flex: 1.4 }]}>Gesture</Text>
          <Text style={[js.th, { flex: 2 }]}>Intended meaning</Text>
          <Text style={[js.th, { flex: 1 }]}>Testers</Text>
          <Text style={[js.th, { flex: 1.2 }]}>Correct</Text>
          <Text style={[js.th, { flex: 1 }]}>Target</Text>
        </View>
        {summary.map(({ g, n, correct, rate }) => (
          <View key={g.name} style={js.tableRow}>
            <Text style={[js.td, { flex: 1.4 }]}>{g.label}</Text>
            <Text style={[js.td, { flex: 2, color: C.quiet }]}>{g.meaning}</Text>
            <Text style={[js.td, { flex: 1 }]}>{n}</Text>
            <Text style={[js.td, { flex: 1.2 }]}>{rate === null ? '–' : `${correct}/${n} (${Math.round(rate * 100)}%)`}</Text>
            <Text style={[js.td, { flex: 1, fontWeight: '700', color: rate === null ? C.quiet : rate >= TARGET ? C.good : C.bad }]}>
              {rate === null ? '–' : rate >= TARGET ? 'Met' : 'Not met'}
            </Text>
          </View>
        ))}
      </View>
    </ScrollView>
  );
};

export default GestureTestView;
