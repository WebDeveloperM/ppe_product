import React, { useState, ReactNode } from 'react';
import Header from '../components/Header/index';
import Sidebar from '../components/Sidebar/index';

const DefaultLayout: React.FC<{ children: ReactNode }> = ({ children }) => {
  const [sidebarOpen, setSidebarOpen] = useState(
    typeof window !== 'undefined' ? window.innerWidth >= 1024 : true
  );

  return (
    <div className="dark:bg-boxdark-2 dark:text-bodydark min-h-screen">
      {}
      <div className="relative flex h-screen overflow-hidden">
        {}
        <Sidebar sidebarOpen={sidebarOpen} setSidebarOpen={setSidebarOpen} />
        {}

        {}
        {sidebarOpen && (
          <div
            className="fixed inset-0 z-40 bg-black/40 lg:hidden"
            onClick={() => setSidebarOpen(false)}
          />
        )}

        {}
        <div className="relative flex flex-1 flex-col overflow-y-auto overflow-x-hidden">
          {}
          <Header sidebarOpen={sidebarOpen} setSidebarOpen={setSidebarOpen} />
          {}

          {}
          <main className="flex-1 bg-gray-2 dark:bg-boxdark-2">
            <div className="p-4 md:p-5 2xl:p-5">
              {children}
            </div>
          </main>
          {}
        </div>
        {}
      </div>
      {}
    </div>
  );
};

export default DefaultLayout;
