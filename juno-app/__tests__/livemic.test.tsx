/**
 * Live Mic tab: the store's handling of live mic events, the laptop word
 * filter, and that the tab renders and asks the robot for live events.
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';
import { useJunoStore, JunoStore } from '../src/components/Juno/useJunoStore';
import { LiveMicView, useJunoLaptopMic } from '../src/components/Juno/LiveMicView';
import { junoWord } from '../src/components/Juno/junoProtocol';

const { act } = ReactTestRenderer;

function renderStore(): { get: () => JunoStore } {
  let store: JunoStore | null = null;
  const Probe = () => {
    store = useJunoStore();
    return null;
  };
  act(() => {
    ReactTestRenderer.create(<Probe />);
  });
  return { get: () => store as unknown as JunoStore };
}

const ev = (s: { get: () => JunoStore }, msg: any) =>
  act(() => {
    s.get().handleEvent({ status: 'juno_event', ...msg });
  });

describe('junoWord (same rules as classify() on the robot)', () => {
  test.each([
    ["I'm done", 'done'],
    ['all done!', 'done'],
    ['not done yet', null],
    ['I didn’t', null],
    ['later please', 'later'],
    ['not now', 'later'],
    ['now', 'now'],
    ['okay', 'yes'],
    ['the puppy', 'pup'],
    ['what a nice day', null],
  ])('%s -> %s', (text, word) => {
    expect(junoWord(text as string)).toBe(word);
  });
});

describe('live mic events', () => {
  test('partials show live, finals become transcript lines', () => {
    const s = renderStore();
    ev(s, { type: 'hear', src: 'robot', kind: 'partial', text: 'do' });
    expect(s.get().partial.robot).toBe('do');
    ev(s, { type: 'hear', src: 'robot', kind: 'final', text: "i'm done", words: [{ w: 'done', c: 0.93 }] });
    expect(s.get().partial.robot).toBe('');
    ev(s, { type: 'hear', src: 'robot', kind: 'rejected', text: 'okay', min_conf: 0.7, words: [{ w: 'okay', c: 0.44 }] });
    ev(s, { type: 'hear', src: 'juno', kind: 'said', text: 'Good morning!' });
    ev(s, { type: 'hear', src: 'laptop', kind: 'remote', text: 'done' }); // laptop already shows its own line
    const t = s.get().transcript;
    expect(t.map((e) => e.kind)).toEqual(['final', 'rejected', 'said']);
    expect(t[1].minConf).toBe(0.7);
    act(() => s.get().clearTranscript());
    expect(s.get().transcript).toHaveLength(0);
  });

  test('level, mic info and hardware volume', () => {
    const s = renderStore();
    ev(s, { type: 'mic_level', level: 0.4, raw: 0.05, gain: 8, clip: false, muted: false, overflows: 0 });
    expect(s.get().micLevel?.gain).toBe(8);
    ev(s, { type: 'mic', mode: 'keywords', detail: 'x', level: 0.1, device: 'USB Audio (hw:2,0)', gain: 8, min_conf: 0.6, highpass: true });
    expect(s.get().mic?.device).toContain('USB');
    expect(s.get().mic?.minConf).toBe(0.6);
    ev(s, { type: 'mic_hw', ok: true, card: '2', controls: [{ name: 'Mic', percent: 90 }] });
    expect(s.get().micHw?.controls?.[0].percent).toBe(90);
  });

  test('recording pieces are joined into one playable clip', () => {
    const s = renderStore();
    ev(s, { type: 'mic_clip', id: 'a', part: 1, parts: 2, data: 'CD' });
    expect(s.get().clipProgress).toBe(0.5);
    expect(s.get().clipUrl).toBeNull();
    ev(s, { type: 'mic_clip', id: 'a', part: 0, parts: 2, data: 'AB' });
    expect(s.get().clipUrl).toBe('data:audio/wav;base64,ABCD');
    expect(s.get().clipProgress).toBeNull();
  });
});

describe('LiveMicView', () => {
  test('asks the robot for live events while open, and stops on leave', () => {
    const sent: any[] = [];
    let store: JunoStore | null = null;
    const sendCmd = (o: any) => void sent.push(o);
    const Host = ({ show }: { show: boolean }) => {
      store = useJunoStore();
      const laptop = useJunoLaptopMic(store, 'connected', sendCmd);
      return show ? <LiveMicView juno={store} connectionStatus="connected" sendJsonCommand={sendCmd} laptop={laptop} /> : null;
    };
    let r: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      r = ReactTestRenderer.create(<Host show={true} />);
    });
    act(() => {
      store!.handleEvent({ status: 'juno_event', type: 'state', state: 'waiting_window' });
    });
    expect(sent).toContainEqual({ command: 'juno', action: 'transcript', on: true, all_words: false }); // heavy recognizer starts off
    act(() => {
      r.update(<Host show={false} />);
    });
    expect(sent).toContainEqual({ command: 'juno', action: 'transcript', on: false });
    act(() => r.unmount());
  });

  test('explains what to do when Juno is not running', () => {
    let tree: ReactTestRenderer.ReactTestRenderer;
    const Host = () => {
      const store = useJunoStore();
      const laptop = useJunoLaptopMic(store, 'connected', () => undefined);
      return <LiveMicView juno={store} connectionStatus="connected" sendJsonCommand={() => undefined} laptop={laptop} />;
    };
    act(() => {
      tree = ReactTestRenderer.create(<Host />);
    });
    const text = JSON.stringify(tree!.toJSON());
    expect(text).toContain('Start Juno on the Juno Operator tab');
    expect(text).toContain('This browser has no speech recognition'); // no Web Speech in tests
    act(() => tree!.unmount());
  });
});

describe('voice volume', () => {
  test('robot config sets the voice boost shown on the Operator tab', () => {
    const s = renderStore();
    expect(s.get().voiceBoost).toBe(1);
    ev(s, { type: 'config', voice_boost: 2 });
    expect(s.get().voiceBoost).toBe(2);
  });
});
