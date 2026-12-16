import { AlertCircle, ArrowRight, Check, Eye, EyeOff, Loader2, ShieldCheck, Activity, Radar, BellRing } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useAuth } from "../auth/AuthProvider";
import { Logo } from "../components/Logo";
import { ThemeToggle } from "../components/ThemeToggle";
import { errorMessage } from "../lib/api";

function Field({
  id,
  label,
  type = "text",
  value,
  onChange,
  placeholder,
  autoComplete,
  required = true,
  minLength,
}: {
  id: string;
  label: string;
  type?: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  autoComplete?: string;
  required?: boolean;
  minLength?: number;
}) {
  const [visible, setVisible] = useState(false);
  const isPassword = type === "password";
  const actualType = isPassword && visible ? "text" : type;
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-[13px] font-medium text-foreground">
        {label}
      </label>
      <div className="relative">
        <input
          id={id}
          type={actualType}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          autoComplete={autoComplete}
          required={required}
          minLength={minLength}
          className="h-10 w-full rounded-lg border border-border bg-background/60 px-3 text-sm text-foreground placeholder:text-muted/60 transition-colors focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
        />
        {isPassword && (
          <button
            type="button"
            onClick={() => setVisible((v) => !v)}
            aria-label={visible ? "Hide password" : "Show password"}
            className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1.5 text-muted hover:text-foreground"
          >
            {visible ? <EyeOff size={15} /> : <Eye size={15} />}
          </button>
        )}
      </div>
    </div>
  );
}

const HIGHLIGHTS = [
  { icon: Radar, title: "Discover every API", text: "Static scanning turns any GitHub repository into a structured, editable catalog." },
  { icon: Activity, title: "Watch what matters", text: "Active checks and real-traffic telemetry side by side, with full request history." },
  { icon: BellRing, title: "Know the moment it breaks", text: "Clean, grouped incidents with email and signed webhook alerts." },
];

export function AuthPage() {
  const { needsSetup, setup, login } = useAuth();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (needsSetup) {
      if (password !== confirm) {
        setError("Passwords do not match.");
        return;
      }
      if (password.length < 10) {
        setError("Password must be at least 10 characters.");
        return;
      }
    }
    setPending(true);
    try {
      if (needsSetup) {
        await setup({ name: name.trim(), email: email.trim(), password });
      } else {
        await login({ email: email.trim(), password });
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="relative min-h-screen overflow-hidden bg-background">
      <div className="pointer-events-none absolute inset-0 auth-grid" aria-hidden="true" />
      <div className="pointer-events-none absolute -left-40 -top-52 h-[34rem] w-[34rem] soft-glow opacity-70" aria-hidden="true" />
      <div className="relative mx-auto grid min-h-screen max-w-6xl lg:grid-cols-[1.05fr_1fr]">
        <section className="hidden flex-col justify-between px-10 py-10 lg:flex xl:px-14">
          <Logo size="lg" />
          <div className="max-w-lg space-y-7 py-10">
            <div className="space-y-4">
              <span className="inline-flex items-center gap-2 rounded-full border border-border bg-surface/80 px-3 py-1 text-xs font-medium text-muted backdrop-blur">
                <span className="live-dot inline-block h-1.5 w-1.5 rounded-full bg-success text-success" />
                Self-hosted API observability
              </span>
              <h1 className="text-[2.65rem] font-semibold leading-[1.08] tracking-tight text-foreground">
                Give us your GitHub URL.
                <br />
                <span className="brand-text">We watch your APIs.</span>
              </h1>
              <p className="text-[15px] leading-relaxed text-muted">
                Find every endpoint, monitor it around the clock, and get a clean alert the moment something breaks — all from your own infrastructure.
              </p>
            </div>
            <ul className="space-y-4">
              {HIGHLIGHTS.map(({ icon: Icon, title, text }) => (
                <li key={title} className="flex gap-3">
                  <span className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-border bg-surface text-primary">
                    <Icon size={15} aria-hidden="true" />
                  </span>
                  <div>
                    <p className="text-sm font-medium text-foreground">{title}</p>
                    <p className="mt-0.5 text-[13px] leading-relaxed text-muted">{text}</p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
          <div className="flex items-center gap-2 text-xs text-muted">
            <ShieldCheck size={14} className="text-success" aria-hidden="true" />
            <span>Static-only repository scanning. Secrets encrypted at rest.</span>
          </div>
        </section>

        <section className="flex items-center justify-center px-5 py-10 sm:px-8">
          <div className="w-full max-w-[420px] animate-fade-up">
            <div className="mb-7 flex items-center justify-between lg:hidden">
              <Logo />
              <ThemeToggle compact />
            </div>
            <div className="mb-5 flex justify-end lg:mb-2">
              <div className="hidden lg:block">
                <ThemeToggle compact />
              </div>
            </div>
            <div className="rounded-2xl border border-border bg-surface/90 p-6 shadow-[var(--shadow-card)] backdrop-blur sm:p-8">
              <div className="mb-6 space-y-1.5">
                <p className="text-xs font-semibold uppercase tracking-[0.14em] text-primary">
                  {needsSetup ? "First-run setup" : "Welcome back"}
                </p>
                <h2 className="text-[1.55rem] font-semibold tracking-tight text-foreground">
                  {needsSetup ? "Create your admin account" : "Sign in to APIMon"}
                </h2>
                <p className="text-[13px] leading-relaxed text-muted">
                  {needsSetup
                    ? "This account owns the workspace. There are no default credentials."
                    : "Use the account you created during first-run setup."}
                </p>
              </div>

              {error && (
                <div role="alert" className="mb-5 flex items-start gap-2.5 rounded-lg border border-danger/30 bg-danger/10 px-3 py-2.5 text-[13px] text-danger">
                  <AlertCircle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
                  <span>{error}</span>
                </div>
              )}

              <form onSubmit={onSubmit} className="space-y-4" noValidate={false}>
                {needsSetup && (
                  <Field id="name" label="Full name" value={name} onChange={setName} placeholder="Alex Morgan" autoComplete="name" />
                )}
                <Field
                  id="email"
                  label="Work email"
                  type="email"
                  value={email}
                  onChange={setEmail}
                  placeholder="you@company.com"
                  autoComplete="email"
                />
                <Field
                  id="password"
                  label="Password"
                  type="password"
                  value={password}
                  onChange={setPassword}
                  placeholder={needsSetup ? "At least 10 characters" : "Enter your password"}
                  autoComplete={needsSetup ? "new-password" : "current-password"}
                  minLength={needsSetup ? 10 : undefined}
                />
                {needsSetup && (
                  <Field
                    id="confirm"
                    label="Confirm password"
                    type="password"
                    value={confirm}
                    onChange={setConfirm}
                    placeholder="Repeat your password"
                    autoComplete="new-password"
                    minLength={10}
                  />
                )}
                {needsSetup && (
                  <ul className="grid gap-1.5 rounded-lg border border-border bg-background/50 px-3 py-2.5 text-xs text-muted">
                    <li className="flex items-center gap-2">
                      <Check size={13} className={password.length >= 10 ? "text-success" : "text-muted/50"} aria-hidden="true" />
                      At least 10 characters
                    </li>
                    <li className="flex items-center gap-2">
                      <Check size={13} className={password.length > 0 && password === confirm ? "text-success" : "text-muted/50"} aria-hidden="true" />
                      Both passwords match
                    </li>
                  </ul>
                )}
                <button
                  type="submit"
                  disabled={pending}
                  className="brand-gradient inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg text-sm font-semibold text-white shadow-lg shadow-indigo-500/20 transition-[filter,transform] hover:brightness-110 active:scale-[0.99] disabled:opacity-60"
                >
                  {pending ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : null}
                  {pending ? (needsSetup ? "Creating workspace…" : "Signing in…") : needsSetup ? "Create account & continue" : "Sign in"}
                  {!pending && <ArrowRight size={15} aria-hidden="true" />}
                </button>
              </form>
            </div>
            <p className="mt-5 text-center text-xs leading-relaxed text-muted">
              {needsSetup
                ? "APIMon runs entirely on your server. Your repository and monitoring data stay with you."
                : "Protected by session security, login rate limiting and optional two-factor authentication."}
            </p>
          </div>
        </section>
      </div>
    </div>
  );
}
