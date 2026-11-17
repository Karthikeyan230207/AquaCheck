"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { LogOut, User, LogIn, History, ArrowRight } from "lucide-react";
import AppPage from "../../components/AppPage";
import { useAuth } from "../../hooks/useAuth";
import { getSupabaseClient } from "../../lib/supabase";
import styles from "./profile.module.css";

export default function ProfilePage() {
  const router = useRouter();
  const { user, loading, error: authError } = useAuth();
  const [error, setError] = useState("");
  const [signingOut, setSigningOut] = useState(false);

  async function signOut() {
    const supabase = getSupabaseClient();
    if (!supabase) {
      setError("Supabase is not configured for this application.");
      return;
    }

    setSigningOut(true);
    setError("");
    try {
      const { error: signOutError } = await supabase.auth.signOut();
      if (signOutError) throw signOutError;
      router.push("/");
      router.refresh();
    } catch (signOutError) {
      setError(
        signOutError instanceof Error
          ? signOutError.message
          : "Could not sign out. Please try again.",
      );
    } finally {
      setSigningOut(false);
    }
  }

  const userInitial = user?.email ? user.email.charAt(0).toUpperCase() : "U";

  return (
    <AppPage
      description="Manage your account session and archived reports."
      eyebrow="ACCOUNT"
      title="Profile & Settings"
    >
      {loading ? (
        <p>Checking your sign-in status…</p>
      ) : authError ? (
        <p className={styles.error} role="alert">
          Could not verify your sign-in status: {authError}
        </p>
      ) : user ? (
        <div className={styles.profileCard}>
          <div className={styles.userBadge}>
            <span className={styles.avatar}>{userInitial}</span>
            <div className={styles.userInfo}>
              <span className={styles.userLabel}>Signed In As</span>
              <span className={styles.email}>{user.email}</span>
            </div>
          </div>

          <div className={styles.actionsRow}>
            <Link href="/history" className={styles.signInButton}>
              <History size={16} />
              <span>View Saved Reports</span>
              <ArrowRight size={14} />
            </Link>

            <button
              className={styles.signOutButton}
              disabled={signingOut}
              onClick={signOut}
              type="button"
            >
              <LogOut size={15} />
              <span>{signingOut ? "Signing out…" : "Sign out"}</span>
            </button>
          </div>
        </div>
      ) : (
        <div className={styles.profileCard}>
          <p>You are currently browsing as a guest.</p>
          <div className={styles.actionsRow}>
            <Link href="/login" className={styles.signInButton}>
              <LogIn size={15} />
              <span>Sign In to Account</span>
            </Link>
          </div>
        </div>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </AppPage>
  );
}
