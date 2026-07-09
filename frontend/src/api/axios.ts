import axios from "axios";
import { BASE_URL, EMPLOYEE_SERVICE_URL } from "../utils/urls";

const axioss = axios.create({
    baseURL: BASE_URL,
    withCredentials: false,
    headers: {
        'Accept': 'application/json',
    }
});

export const employeeServiceAxios = axios.create({
    baseURL: EMPLOYEE_SERVICE_URL,
    withCredentials: false,
    headers: {
        'Accept': 'application/json',
    }
});

axioss.interceptors.request.use(
    async (config) => {
        const token = localStorage.getItem("token");
        if (token) {
            config.headers.Authorization = `Token ${token}`;
        }
        return config;
    },
    (error) => {
        return Promise.reject(error);
    }
);

employeeServiceAxios.interceptors.request.use(
    async (config) => {
        const token = localStorage.getItem("token");
        if (token) {
            config.headers.Authorization = `Token ${token}`;
        }
        return config;
    },
    (error) => {
        return Promise.reject(error);
    }
);

axioss.interceptors.response.use(
    (response) => response,
    (error) => {
        const status = error?.response?.status;
        if (status === 401) {
            localStorage.clear();
            const currentPath = window.location.pathname;
            if (currentPath !== '/auth/signin') {
                window.location.replace('/auth/signin');
            }
        }
        return Promise.reject(error);
    }
);

export default axioss;
