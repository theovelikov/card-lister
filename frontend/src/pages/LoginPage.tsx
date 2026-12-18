import { useAuth } from "@/hooks/useAuth";
import { Eye, EyeOff, Loader2, Lock, Mail } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

export default function LoginPage() {
  const { signInWithGoogle, signInWithEmail, signUp, isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const [mode, setMode] = useState<"signin" | "signup">("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [signUpSuccess, setSignUpSuccess] = useState(false);

  // If already authenticated, navigate away
  if (isAuthenticated) {
    navigate("/", { replace: true });
    return null;
  }

  const handleGoogleSignIn = async () => {
    setError(null);
    setIsSubmitting(true);
    try {
      await signInWithGoogle();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Google sign-in failed");
      setIsSubmitting(false);
    }
  };

  const handleEmailSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!email.trim() || !password) {
      setError("Please enter your email and password");
      return;
    }

    if (mode === "signup" && password !== confirmPassword) {
      setError("Passwords do not match");
      return;
    }

    if (mode === "signup" && password.length < 6) {
      setError("Password must be at least 6 characters");
      return;
    }

    setIsSubmitting(true);
    try {
      if (mode === "signin") {
        await signInWithEmail(email, password);
        navigate("/", { replace: true });
      } else {
        await signUp(email, password);
        setSignUpSuccess(true);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Authentication failed");
    } finally {
      setIsSubmitting(false);
    }
  };

  const toggleMode = () => {
    setMode(mode === "signin" ? "signup" : "signin");
    setError(null);
    setSignUpSuccess(false);
    setConfirmPassword("");
  };

  return (
    <div className="flex min-h-dvh items-center justify-center bg-page px-4">
      <div className="w-full max-w-sm">
        <div className="card-panel">
          {/* Logo + Title */}
          <div className="flex flex-col items-center gap-3 pb-6">
            <img src="/logo.svg" alt="Card Lister" className="h-16 w-16 rounded-2xl object-cover shadow-elevated" />
            <div className="text-center">
              <h1 className="text-xl font-semibold text-content-primary">Card Lister</h1>
              <p className="text-sm text-content-muted">Pokemon TCG</p>
            </div>
          </div>

          {signUpSuccess ? (
            <div className="rounded-lg border border-success/20 bg-success/5 p-4 text-center">
              <p className="text-sm font-medium text-success">Check your email</p>
              <p className="mt-1 text-xs text-content-secondary">
                We sent a confirmation link to <strong>{email}</strong>. Click it to activate your account.
              </p>
              <button onClick={toggleMode} className="mt-3 text-sm font-medium text-accent hover:text-accent-hover">
                Back to sign in
              </button>
            </div>
          ) : (
            <>
              {/* Google sign-in */}
              <button
                onClick={handleGoogleSignIn}
                disabled={isSubmitting}
                className="btn-primary w-full justify-center"
              >
                {isSubmitting ? (
                  <Loader2 size={16} className="animate-spin" />
                ) : (
                  <svg className="h-4 w-4" viewBox="0 0 24 24">
                    <path
                      fill="currentColor"
                      d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92a5.06 5.06 0 0 1-2.2 3.32v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.1z"
                    />
                    <path
                      fill="currentColor"
                      d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
                    />
                    <path
                      fill="currentColor"
                      d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"
                    />
                    <path
                      fill="currentColor"
                      d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"
                    />
                  </svg>
                )}
                Sign in with Google
              </button>

              {/* Divider */}
              <div className="relative my-5">
                <div className="absolute inset-0 flex items-center">
                  <div className="w-full border-t border-border" />
                </div>
                <div className="relative flex justify-center">
                  <span className="bg-surface px-3 text-xs text-content-muted dark:bg-overlay/[0.03]">or</span>
                </div>
              </div>

              {/* Email form */}
              <form onSubmit={handleEmailSubmit} className="flex flex-col gap-3">
                <div className="relative">
                  <Mail size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
                  <input
                    type="email"
                    placeholder="Email address"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="input-field pl-9"
                    autoComplete="email"
                  />
                </div>

                <div className="relative">
                  <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
                  <input
                    type={showPassword ? "text" : "password"}
                    placeholder="Password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="input-field pl-9 pr-9"
                    autoComplete={mode === "signin" ? "current-password" : "new-password"}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-content-muted hover:text-content-secondary"
                    tabIndex={-1}
                  >
                    {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>

                {mode === "signup" && (
                  <div className="relative">
                    <Lock size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
                    <input
                      type={showPassword ? "text" : "password"}
                      placeholder="Confirm password"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      className="input-field pl-9"
                      autoComplete="new-password"
                    />
                  </div>
                )}

                {error && (
                  <p className="rounded-md bg-red-500/10 px-3 py-2 text-xs text-red-500 dark:text-red-400">{error}</p>
                )}

                <button type="submit" disabled={isSubmitting} className="btn-secondary w-full justify-center py-2">
                  {isSubmitting && <Loader2 size={15} className="animate-spin" />}
                  {mode === "signin" ? "Sign in" : "Create account"}
                </button>
              </form>

              {/* Toggle mode */}
              <p className="mt-4 text-center text-xs text-content-muted">
                {mode === "signin" ? "Don't have an account?" : "Already have an account?"}{" "}
                <button onClick={toggleMode} className="font-medium text-accent hover:text-accent-hover">
                  {mode === "signin" ? "Sign up" : "Sign in"}
                </button>
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
