import Breadcrumb from '../../components/Breadcrumbs/Breadcrumb';
import { Navigate } from 'react-router-dom';
import { isAuthenticated } from '../../utils/auth';
import EditEmployeeInfo from './EditEmployeeInfo.tsx';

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
            <EditEmployeeInfo />
          </div>
        </div>
      </div>
    </>
  );
};

export default EditCompyuterPage;
