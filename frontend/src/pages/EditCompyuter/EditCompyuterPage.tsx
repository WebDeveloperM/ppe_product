import Breadcrumb from '../../components/Breadcrumbs/Breadcrumb';
import { Navigate } from 'react-router-dom';
import { Tabs } from 'flowbite-react';
import { isAuthenticated } from '../../utils/auth';
import EditEmployeeInfo from './EditEmployeeInfo.tsx';
import PpeNormsTab from './PpeNormsTab.tsx';

const customTheme = {
  tablist: {
    tabitem: {
      base: 'p-4',
      active: {
        on: 'border-b-2 border-red-500',
        off: 'border-transparent',
      },
    },
  },
};

const EditCompyuterPage = () => {
  if (!isAuthenticated()) {
    return <Navigate to="/auth/signin" />;
  }
  return (
    <>
      <Breadcrumb pageName="Редактирование компьютер" />

      <div className="grid grid-cols-1 sm:grid-cols-4">
        <div className="col-span-4">
          <div className="rounded-sm border border-stroke bg-white shadow-default dark:border-strokedark dark:bg-boxdark">
            <Tabs aria-label="Редактирование сотрудника" theme={customTheme}>
              <Tabs.Item active title="Персональные данные">
                <EditEmployeeInfo />
              </Tabs.Item>
              <Tabs.Item title="Нормы выдачи">
                <PpeNormsTab />
              </Tabs.Item>
            </Tabs>
          </div>
        </div>
      </div>
    </>
  );
};

export default EditCompyuterPage;
