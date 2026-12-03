/**
 * Tests for the Juno additions: the event store and the three Juno tabs.
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';
import { useJunoStore, JunoStore } from '../src/components/Juno/useJunoStore';
import { JunoOperatorView } from '../src/components/Juno/JunoOperatorView';
import { JunoParentView } from '../src/components/Juno/JunoParentView';
import { GestureTestView } from '../src/components/Juno/GestureTestView';
import { JUNO_GESTURES } from '../src/components/Juno/junoProtocol';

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

beforeEach(() => {
  try {
    (globalThis as any).localStorage?.clear();
  } catch {}
});

describe('useJunoStore', () => {
  test('starts idle and not running', () => {
    const s = renderStore();
    expect(s.get().state).toBe('idle');
    expect(s.get().running).toBe(false);
  });

  test('does not claim Juno is running until the robot says it started', () => {
    const s = renderStore();
    act(() => s.get().observeDaemon({ status: 'error', message: "Script 'juno' not found" }));
    expect(s.get().running).toBe(false);
    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py', type: 'core' }));
    expect(s.get().state).toBe('loading');
    expect(s.get().running).toBe(true);
    expect(s.get().ready).toBe(false);
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'ready' }));
    expect(s.get().state).toBe('waiting_window');
    expect(s.get().ready).toBe(true);
  });

  test('marks Juno stopped when its process completes or is stopped', () => {
    const s = renderStore();
    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    act(() => s.get().observeDaemon({ status: 'success', event: 'completed', name: 'juno.py' }));
    expect(s.get().state).toBe('stopped');
    expect(s.get().running).toBe(false);

    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    act(() => s.get().observeDaemon({ status: 'stopped', message: 'Stopped' }));
    expect(s.get().running).toBe(false);
  });

  test('ignores other activities finishing', () => {
    const s = renderStore();
    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    act(() => s.get().observeDaemon({ status: 'success', event: 'completed', name: 'dance.py' }));
    expect(s.get().running).toBe(true);
  });

  test('follows state, heard, log, streak, alert and config events', () => {
    const s = renderStore();
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'state', state: 'greet', dose: 'bedtime' }));
    expect(s.get().state).toBe('greet');
    expect(s.get().dose).toBe('bedtime');
    expect(s.get().prompts).toBe(0);

    act(() => s.get().handleEvent({ status: 'juno_event', type: 'state', state: 'silent_prompt', prompts: 2 }));
    expect(s.get().prompts).toBe(2);

    act(() => s.get().handleEvent({ status: 'juno_event', type: 'heard', word: 'later' }));
    expect(s.get().lastHeard).toBe('later');

    act(() =>
      s.get().handleEvent({ status: 'juno_event', type: 'log', dose: 'bedtime', result: 'not_confirmed', mode: 'voice', prompts: 2 })
    );
    expect(s.get().log).toHaveLength(1);
    expect(s.get().log[0].result).toBe('not_confirmed');

    act(() => s.get().handleEvent({ status: 'juno_event', type: 'alert', message: 'Bedtime dose not confirmed' }));
    expect(s.get().alert?.message).toBe('Bedtime dose not confirmed');

    act(() => s.get().handleEvent({ status: 'juno_event', type: 'streak', streak: 4 }));
    expect(s.get().streak).toBe(4);

    act(() => s.get().handleEvent({ status: 'juno_event', type: 'config', mode: 'photo', face: 'pup', demo_timing: false }));
    expect(s.get().mode).toBe('photo');
    expect(s.get().face).toBe('pup');
    expect(s.get().demoTiming).toBe(false);
  });

  test('treats anything but "confirmed" as not confirmed (never a false dose-taken entry)', () => {
    const s = renderStore();
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'log', result: 'maybe' }));
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'log' }));
    expect(s.get().log.every((e) => e.result === 'not_confirmed')).toBe(true);
  });

  test('ignores malformed messages', () => {
    const s = renderStore();
    act(() => {
      s.get().handleEvent(null);
      s.get().handleEvent({ status: 'juno_event', type: 'state', state: 42 });
      s.get().handleEvent({ status: 'something_else', type: 'log' });
    });
    expect(s.get().state).toBe('idle');
    expect(s.get().log).toHaveLength(0);
  });

  test('sample data and clear', () => {
    const s = renderStore();
    act(() => s.get().loadSampleData());
    expect(s.get().log.length).toBeGreaterThan(0);
    expect(s.get().alert).not.toBeNull();
    act(() => s.get().clearLog());
    expect(s.get().log).toHaveLength(0);
    expect(s.get().streak).toBe(0);
    expect(s.get().alert).toBeNull();
  });
});

describe('Juno views', () => {
  test('gesture list matches the six gestures in the design plan', () => {
    expect(JUNO_GESTURES.map((g) => g.name)).toEqual([
      'juno_hello',
      'juno_point',
      'juno_choose',
      'juno_my_turn',
      'juno_wait',
      'juno_high_five',
    ]);
  });

  test('operator sends nothing while disconnected', () => {
    const s = renderStore();
    const send = jest.fn();
    let tree: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      tree = ReactTestRenderer.create(
        <JunoOperatorView juno={s.get()} connectionStatus="disconnected" isRobotCalibrated={null} sendJsonCommand={send} onGoToConnect={() => {}} />
      );
    });
    const hello = tree!.root.findAll((n) => n.props.accessibilityLabel === 'Hello' && typeof n.props.onPress !== 'undefined');
    hello.forEach((n) => n.props.onPress && n.props.onPress());
    expect(send).not.toHaveBeenCalled();
  });

  test('operator gestures go through the running Juno routine only', () => {
    const s = renderStore();
    const send = jest.fn();
    const mount = () => {
      let tree: ReactTestRenderer.ReactTestRenderer;
      act(() => {
        tree = ReactTestRenderer.create(
          <JunoOperatorView juno={s.get()} connectionStatus="connected" isRobotCalibrated={true} sendJsonCommand={send} onGoToConnect={() => {}} />
        );
      });
      return tree!.root.findAll((n) => n.props.accessibilityLabel === 'Point' && typeof n.props.onPress === 'function');
    };
    // Not running yet: the Point button is disabled (no press handler)
    expect(mount()).toHaveLength(0);
    expect(send).not.toHaveBeenCalled();

    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    expect(mount()).toHaveLength(0); // still loading
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'ready' }));
    const after = mount();
    expect(after.length).toBeGreaterThan(0);
    act(() => after[0].props.onPress());
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ command: 'juno', action: 'gesture', name: 'juno_point' }));
    expect(send.mock.calls[0][0].now).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);
  });

  test('Start asks first and only launches Juno if nobody answers', () => {
    jest.useFakeTimers();
    const s = renderStore();
    const send = jest.fn();
    const mount = () => {
      let tree: ReactTestRenderer.ReactTestRenderer;
      act(() => {
        tree = ReactTestRenderer.create(
          <JunoOperatorView juno={s.get()} connectionStatus="connected" isRobotCalibrated={true} sendJsonCommand={send} onGoToConnect={() => {}} />
        );
      });
      return tree!;
    };
    // 1) Juno is not running: hello, no answer, then run
    let tree = mount();
    act(() => tree.root.find((n) => n.props.accessibilityLabel === '1. Start Juno' && typeof n.props.onPress === 'function').props.onPress());
    expect(send.mock.calls[0][0]).toEqual(expect.objectContaining({ command: 'juno', action: 'hello' }));
    act(() => { jest.advanceTimersByTime(1600); });
    expect(send.mock.calls[1][0]).toEqual({ command: 'run', name: 'juno' });

    // 2) Juno already running (started at power-on): it answers, so no second launch
    send.mockClear();
    tree = mount();
    act(() => tree.root.find((n) => n.props.accessibilityLabel === '1. Start Juno' && typeof n.props.onPress === 'function').props.onPress());
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'state', state: 'choose_face' }));
    act(() => {
      tree.update(<JunoOperatorView juno={s.get()} connectionStatus="connected" isRobotCalibrated={true} sendJsonCommand={send} onGoToConnect={() => {}} />);
    });
    act(() => { jest.advanceTimersByTime(1600); });
    expect(send.mock.calls.map((c) => c[0].command)).toEqual(['juno']); // hello only, no 'run'
    jest.useRealTimers();
  });

  test('while the child picks a face, the backup buttons are pup, cat, bear', () => {
    const s = renderStore();
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'state', state: 'choose_face' }));
    const send = jest.fn();
    let tree: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      tree = ReactTestRenderer.create(
        <JunoOperatorView juno={s.get()} connectionStatus="connected" isRobotCalibrated={true} sendJsonCommand={send} onGoToConnect={() => {}} />
      );
    });
    const b = tree!.root.findAll((n) => n.props.accessibilityLabel === '"bear"' && typeof n.props.onPress === 'function');
    expect(b.length).toBeGreaterThan(0);
    act(() => b[0].props.onPress());
    expect(send.mock.calls[0][0]).toEqual(expect.objectContaining({ command: 'juno', action: 'input', word: 'bear' }));
  });

  test('Start dose now appears only when Juno is ready, and sends the laptop time', () => {
    const s = renderStore();
    const send = jest.fn();
    const find = () => {
      let tree: ReactTestRenderer.ReactTestRenderer;
      act(() => {
        tree = ReactTestRenderer.create(
          <JunoOperatorView juno={s.get()} connectionStatus="connected" isRobotCalibrated={true} sendJsonCommand={send} onGoToConnect={() => {}} />
        );
      });
      return tree!.root.findAll((n) => n.props.accessibilityLabel === 'Start dose now' && typeof n.props.onPress === 'function');
    };
    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    expect(find()).toHaveLength(0); // loading: not pressable yet
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'ready' }));
    const btn = find();
    expect(btn.length).toBeGreaterThan(0);
    act(() => btn[0].props.onPress());
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ command: 'juno', action: 'start_dose', dose: 'morning' }));
    expect(typeof send.mock.calls[0][0].now).toBe('string');
  });

  test('parent view and gesture test render', () => {
    const s = renderStore();
    act(() => s.get().loadSampleData());
    act(() => {
      ReactTestRenderer.create(<JunoParentView juno={s.get()} connectionStatus="disconnected" sendJsonCommand={jest.fn()} />);
      ReactTestRenderer.create(<GestureTestView connectionStatus="disconnected" sendJsonCommand={jest.fn()} junoRunning={false} />);
    });
  });
});

describe('Gesture Studio', () => {
  const { GestureStudioView, poseAt } = require('../src/components/Juno/GestureStudioView');

  const defs = {
    juno_point: [
      { time: 0.8, motors: { right_shoulder: 0.4, neck: -0.5 } },
      { time: 2.3, motors: { right_shoulder: 0.4 } },
      { time: 3.0, motors: { right_shoulder: 0, neck: 0 } },
    ],
  };

  function readyStore() {
    const s = renderStore();
    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'ready' }));
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'gestures', defs, defaults: defs }));
    return s;
  }

  const press = (tree: ReactTestRenderer.ReactTestRenderer, label: string) => {
    const n = tree.root.findAll((x) => x.props.accessibilityLabel === label && typeof x.props.onPress === 'function');
    expect(n.length).toBeGreaterThan(0);
    act(() => n[0].props.onPress());
  };

  test('poseAt carries earlier values forward (sparse keyframes)', () => {
    expect(poseAt(defs.juno_point, 1)).toEqual({ right_shoulder: 0.4, neck: -0.5 });
    expect(poseAt(defs.juno_point, 2)).toEqual({ right_shoulder: 0, neck: 0 });
  });

  test('store keeps gestures, test photos and errors from the robot', () => {
    const s = readyStore();
    expect(s.get().gestures).toEqual(defs);
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'test_photo', jpeg_b64: 'abc' }));
    expect(s.get().testPhotoB64).toBe('abc');
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'error', message: 'unknown motor: tail' }));
    expect(s.get().lastError).toBe('unknown motor: tail');
  });

  test('editing a motor moves the robot live (after a short delay) and Save sends the gesture', () => {
    jest.useFakeTimers();
    const s = readyStore();
    const send = jest.fn();
    let tree: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      tree = ReactTestRenderer.create(<GestureStudioView juno={s.get()} connectionStatus="connected" sendJsonCommand={send} />);
    });
    press(tree!, 'Right shoulder plus 0.1');
    press(tree!, 'Right shoulder plus 0.1'); // two quick clicks -> one move
    expect(send).not.toHaveBeenCalled();
    act(() => {
      jest.advanceTimersByTime(300);
    });
    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenLastCalledWith({ command: 'juno', action: 'pose', motors: { right_shoulder: 0.6, neck: -0.5 } });

    const saveBtn = tree!.root.findAll((x) => x.props.accessibilityRole === 'button' && typeof x.props.onPress === 'function' &&
      x.findAll((c) => c.props.children === 'Save to robot').length > 0);
    act(() => saveBtn[0].props.onPress());
    const saved = send.mock.calls.find((c) => c[0].action === 'save_gesture')[0];
    expect(saved.name).toBe('juno_point');
    expect(saved.frames[0].motors.right_shoulder).toBe(0.6);
    expect(saved.frames).toHaveLength(3);
    jest.useRealTimers();
  });

  test('nothing is sent until Juno is ready', () => {
    const s = renderStore();
    const send = jest.fn();
    act(() => {
      ReactTestRenderer.create(<GestureStudioView juno={s.get()} connectionStatus="connected" sendJsonCommand={send} />);
    });
    expect(send).not.toHaveBeenCalled();
  });
});

describe('Operator face and camera', () => {
  test('face buttons are pup, cat, bear; test photo and ask-face send commands', () => {
    const s = renderStore();
    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'ready' }));
    const send = jest.fn();
    let tree: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      tree = ReactTestRenderer.create(
        <JunoOperatorView juno={s.get()} connectionStatus="connected" isRobotCalibrated={true} sendJsonCommand={send} onGoToConnect={() => {}} />
      );
    });
    const labels = tree!.root.findAll((n) => typeof n.props.accessibilityLabel === 'string').map((n) => n.props.accessibilityLabel);
    expect(labels).toEqual(expect.arrayContaining(['Pup', 'Cat', 'Bear']));
    expect(labels).not.toContain('Pebble');
    const tap = (label: string) => {
      const n = tree!.root.findAll((x) => x.props.accessibilityLabel === label && typeof x.props.onPress === 'function');
      act(() => n[0].props.onPress());
    };
    tap('Take a test photo');
    tap('Ask the child to pick a face');
    tap('Cat');
    const actions = send.mock.calls.map((c) => c[0].action);
    expect(actions).toEqual(['test_photo', 'ask_face', 'set']);
    expect(send.mock.calls[2][0].face).toBe('cat');
  });
});

describe('Medicine count, evidence and reconnect', () => {
  const { checkMessage } = require('../src/components/Juno/JunoParentView');

  test('store keeps supply, mic, config, full log and parent confirmations', () => {
    const s = renderStore();
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'supply', doses_left: 9, per_day: 2, runs_out: '2026-12-12', last_check: null }));
    expect(s.get().supply?.doses_left).toBe(9);
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'mic', mode: 'keywords', detail: 'Vosk' }));
    expect(s.get().mic?.mode).toBe('keywords');
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'config', child_name: 'Maya', home: true }));
    expect(s.get().childName).toBe('Maya');
    expect(s.get().home).toBe(true);
    act(() =>
      s.get().handleEvent({
        status: 'juno_event',
        type: 'log_full',
        entries: [
          { id: 'a', time: '2026-12-07T08:00:00', dose: 'morning', result: 'confirmed', mode: 'camera', prompts: 1 },
          { id: 'b', time: '2026-12-07T20:00:00', dose: 'bedtime', result: 'confirmed', mode: 'voice', prompts: 1 },
        ],
      })
    );
    expect(s.get().log.map((e) => e.id)).toEqual(['b', 'a']); // newest first
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'log_update', id: 'b', parent_confirmed: true }));
    expect(s.get().log[0].parent_confirmed).toBe(true);
    // a live log event with the same id replaces, never duplicates
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'log', id: 'b', result: 'confirmed', mode: 'voice' }));
    expect(s.get().log.filter((e) => e.id === 'b')).toHaveLength(1);
  });

  test('"Juno is not running" reply after hello means idle, other errors are shown', () => {
    const s = renderStore();
    act(() => s.get().handleEvent({ status: 'juno_error', message: 'Juno is not running. Start it first (run juno).' }));
    expect(s.get().state).toBe('idle');
    expect(s.get().lastError).toBeNull();
    act(() => s.get().handleEvent({ status: 'juno_error', message: 'Could not reach Juno' }));
    expect(s.get().lastError).toBe('Could not reach Juno');
  });

  test('count check messages', () => {
    const base = { doses_left: 10, per_day: 2, runs_out: null, refill_amount: 20, refilled_at: null };
    expect(checkMessage(null)).toBeNull();
    expect(checkMessage({ ...base, last_check: { time: '', counted: 10, expected: 10, diff: 0 } }).ok).toBe(true);
    const more = checkMessage({ ...base, last_check: { time: '', counted: 11, expected: 10, diff: 1 } });
    expect(more.ok).toBe(false);
    expect(more.text).toMatch(/may not have been taken/);
    const fewer = checkMessage({ ...base, last_check: { time: '', counted: 8, expected: 10, diff: -2 } });
    expect(fewer.text).toMatch(/2 fewer doses/);
  });

  test('parent view sends refill, count and confirm', () => {
    const s = renderStore();
    act(() =>
      s.get().handleEvent({
        status: 'juno_event',
        type: 'log',
        id: 'x1',
        time: new Date().toISOString(),
        dose: 'morning',
        result: 'confirmed',
        mode: 'voice',
        prompts: 1,
      })
    );
    const send = jest.fn();
    let tree: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      tree = ReactTestRenderer.create(<JunoParentView juno={s.get()} connectionStatus="connected" sendJsonCommand={send} />);
    });
    const input = (label: string) => tree!.root.find((n) => n.props.accessibilityLabel === label && typeof n.props.onChangeText === 'function');
    act(() => input('Doses in the new bottle').props.onChangeText('30'));
    act(() => input('Doses counted').props.onChangeText('28'));
    const byText = (text: string) =>
      tree!.root.findAll((n) => typeof n.props.onPress === 'function' && n.findAll((c) => c.props.children === text).length > 0)[0];
    act(() => byText('Set doses').props.onPress());
    act(() => byText('Check count').props.onPress());
    const confirm = tree!.root.find((n) => n.props.accessibilityLabel === 'Confirm morning dose' && typeof n.props.onPress === 'function');
    act(() => confirm.props.onPress());
    expect(send.mock.calls.map((c) => c[0])).toEqual([
      { command: 'juno', action: 'set_supply', doses: 30 },
      { command: 'juno', action: 'count_check', counted: 28 },
      { command: 'juno', action: 'parent_confirm', id: 'x1' },
    ]);
  });

  test('camera-confirmed doses need no parent confirm button', () => {
    const s = renderStore();
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'log', id: 'c1', time: new Date().toISOString(), dose: 'morning', result: 'confirmed', mode: 'camera' }));
    let tree: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      tree = ReactTestRenderer.create(<JunoParentView juno={s.get()} connectionStatus="connected" sendJsonCommand={jest.fn()} />);
    });
    expect(tree!.root.findAll((n) => n.props.accessibilityLabel === 'Confirm morning dose')).toHaveLength(0);
  });

  test('operator saves child name and power-on choice', () => {
    const s = renderStore();
    act(() => s.get().observeDaemon({ status: 'starting', name: 'juno.py' }));
    act(() => s.get().handleEvent({ status: 'juno_event', type: 'ready' }));
    const send = jest.fn();
    let tree: ReactTestRenderer.ReactTestRenderer;
    act(() => {
      tree = ReactTestRenderer.create(
        <JunoOperatorView juno={s.get()} connectionStatus="connected" isRobotCalibrated={true} sendJsonCommand={send} onGoToConnect={() => {}} />
      );
    });
    const nameInput = tree!.root.find((n) => n.props.accessibilityLabel === "Child's name" && typeof n.props.onChangeText === 'function');
    act(() => nameInput.props.onChangeText('Maya '));
    const save = tree!.root.findAll((n) => n.props.accessibilityLabel === 'Save name' && typeof n.props.onPress === 'function')[0];
    act(() => save.props.onPress());
    const home = tree!.root.findAll((n) => n.props.accessibilityLabel === 'Power on: start Juno' && typeof n.props.onPress === 'function')[0];
    act(() => home.props.onPress());
    const sent = send.mock.calls.map((c) => c[0]);
    expect(sent[0]).toEqual(expect.objectContaining({ command: 'juno', action: 'set', child_name: 'Maya' }));
    expect(sent[1]).toEqual(expect.objectContaining({ command: 'juno', action: 'set', home: true }));
  });
});
