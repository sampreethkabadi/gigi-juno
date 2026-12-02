/**
 * Juno <-> robot message protocol.
 *
 * Everything travels over the same daemon connection the calibration tab uses
 * (Bluetooth Web Serial or WebSocket), one JSON object per line.
 *
 * Laptop -> robot
 *   {command: 'run', name: 'juno'}                          start the Juno activity
 *   {command: 'stop'}                                       stop it and release motors
 *   {command: 'juno', action: 'start_dose', dose}           open the dose window now
 *   {command: 'juno', action: 'input', word}                operator backup: "child said done/now/later"
 *   {command: 'juno', action: 'gesture', name}              play one gesture during the routine
 *   {command: 'juno', action: 'say', text}                  speak one line during the routine
 *   {command: 'juno', action: 'alert'}                      force the private caregiver alert
 *   {command: 'juno', action: 'set', mode?, face?, demo_timing?}
 *   {command: 'juno', action: 'reset_streak'}
 *   {command: 'calib_test_gesture', gesture}               gesture when Juno is NOT running
 *                                                           (already supported by the professor's daemon)
 *
 * Robot -> laptop (printed by juno.py as `JUNO_EVENT {...}` and forwarded by the daemon)
 *   {status: 'juno_event', type: 'state', state, prompts?, dose?}
 *   {status: 'juno_event', type: 'heard', word}
 *   {status: 'juno_event', type: 'log', dose, result, mode, prompts, time}
 *   {status: 'juno_event', type: 'alert', message, time}
 *   {status: 'juno_event', type: 'streak', streak}
 *   {status: 'juno_event', type: 'photo', jpeg_b64}
 *   {status: 'juno_event', type: 'config', mode?, face?, demo_timing?}
 */

export type JunoState =
  | 'idle'
  | 'waiting_window'
  | 'greet'
  | 'choose'
  | 'later_wait'
  | 'my_turn'
  | 'wait_confirm'
  | 'silent_prompt'
  | 'celebrate'
  | 'alerted'
  | 'done'
  | 'stopped';

export type ConfirmMode = 'voice' | 'photo';
export type JunoFace = 'pebble' | 'pup' | 'cat' | 'bear';
export type DoseResult = 'confirmed' | 'not_confirmed';

export interface JunoLogEntry {
  id: string;
  time: string; // ISO
  dose: string; // "morning" | "bedtime" | free text
  result: DoseResult;
  mode: ConfirmMode | 'operator';
  prompts: number;
}

export interface JunoGesture {
  name: string; // key in BASIC_GESTURES on the robot
  label: string;
  meaning: string; // what testers should read it as
}

// Table 2 of the design plan
export const JUNO_GESTURES: JunoGesture[] = [
  { name: 'juno_hello', label: 'Hello', meaning: 'Greeting / hello' },
  { name: 'juno_point', label: 'Point', meaning: 'Look at the medicine' },
  { name: 'juno_choose', label: 'Choose', meaning: 'Pick one of two options' },
  { name: 'juno_my_turn', label: "Juno's turn", meaning: 'Me first / my turn' },
  { name: 'juno_wait', label: 'Wait', meaning: 'Wait / take your time' },
  { name: 'juno_high_five', label: 'High five', meaning: 'Celebrate / high five' },
];

// Scripted lines from section 3.2 of the design plan
export const JUNO_LINES: { label: string; text: string; gesture?: string }[] = [
  { label: 'Greeting', text: "Good morning! It's medicine time.", gesture: 'juno_hello' },
  { label: 'Offer choice', text: 'Do you want to take it now, or after your last bite?', gesture: 'juno_choose' },
  { label: "Juno's turn", text: 'My turn first... your turn!', gesture: 'juno_my_turn' },
  { label: 'Celebrate', text: "High five! That's four days in a row.", gesture: 'juno_high_five' },
];

export const STATE_LABELS: Record<JunoState, string> = {
  idle: 'Not running',
  waiting_window: 'Waiting for dose time',
  greet: 'Greeting the child',
  choose: 'Offering a choice',
  later_wait: 'Child chose "later" (waiting)',
  my_turn: "Juno's turn (modeling)",
  wait_confirm: 'Waiting for "done"',
  silent_prompt: 'Silent reminder on screen (prompt 2)',
  celebrate: 'Dose confirmed, celebrating',
  alerted: 'Caregiver alerted privately',
  done: 'Routine finished',
  stopped: 'Stopped',
};

export const ACTIVE_STATES: JunoState[] = [
  'waiting_window',
  'greet',
  'choose',
  'later_wait',
  'my_turn',
  'wait_confirm',
  'silent_prompt',
  'celebrate',
  'alerted',
];
