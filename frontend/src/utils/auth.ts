import { NavigateFunction } from "react-router-dom"
import axioss from "../api/axios"



export async function logout(navigate: NavigateFunction) {
    try { await axioss.post('/users/logout/'); } catch {  }
    localStorage.clear()
    navigate("/auth/signin")
}

export function isAuthenticated() {
    const now = new Date();
    const expires_at = localStorage.getItem("expires_at");
    const token = localStorage.getItem("token");
    const isLogin = localStorage.getItem("isLogin");
    
    if (!expires_at || !token || isLogin !== 'true') return false;
    if (token === 'undefined' || token === 'null') return false;
    
    const targetDate = new Date(expires_at);
    if (isNaN(targetDate.getTime())) return false;
    
    return now < targetDate;
}






export function checktToken() {
    return true
}
